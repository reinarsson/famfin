"""Blueprint model validation, loader errors and detection."""

from pathlib import Path

import bp_samples
import pytest
from bp_samples import write

from famfin.blueprints.loader import BlueprintLoader, BlueprintLoadError
from famfin.blueprints.model import Blueprint

SENTINEL = "SENTINEL-9f3"


def load_errors(bdir: Path) -> list[str]:
    return BlueprintLoader([bdir], strict=False).errors


def bank(**edits: str) -> str:
    text = bp_samples.BANK_TOML
    for old, new in edits.items():
        text = text.replace(old.replace("__", " "), new)
    return text


def test_valid_examples_load_and_builtin_dir_is_empty(bank_bp: Path, broker_bp: Path) -> None:
    loader = BlueprintLoader([bank_bp.parent], include_builtin=True)
    assert loader.list_blueprints() == [("example-bank-csv", 1), ("example-broker-xml", 1)]
    assert loader.load("example-bank-csv", 1).status == "approved"
    assert loader.path_of("example-bank-csv", 1) == bank_bp
    assert BlueprintLoader([]).list_blueprints() == []
    with pytest.raises(KeyError):
        loader.load("nope", 1)
    with pytest.raises(KeyError):
        loader.newest("nope")
    # a missing directory is skipped, the same directory twice is loaded once
    assert BlueprintLoader([bank_bp.parent / "x", bank_bp.parent, bank_bp.parent]).errors == []


@pytest.mark.parametrize(
    ("toml", "expected"),
    [
        (
            bp_samples.BANK_TOML.replace("[detect]", "[detect]\nbogus = 'SENTINEL-9f3'"),
            "[detect] bogus: Extra inputs are not permitted",
        ),
        (
            bp_samples.BANK_TOML.replace('kind = "delimited"', 'kind = "SENTINEL-9f3"'),
            "[blueprint] kind: Input should be",
        ),
        (
            bp_samples.BANK_TOML.replace("version = 1", 'version = "SENTINEL-9f3"'),
            "[blueprint] version:",
        ),
        (
            bp_samples.BANK_TOML.replace('kind = "delimited"\n', ""),
            "[blueprint] kind: Field required",
        ),
        (
            bp_samples.BANK_TOML.replace('[account]\ncolumn = "Account"\n', ""),
            "[account] (section): Field required",
        ),
        (
            bp_samples.BANK_TOML.replace(
                'column = "Text", strip = true', 'column = "Text", path = "x"'
            ),
            "[transactions] fields.description: exactly one of column",
        ),
        (
            bp_samples.BANK_TOML.replace('debit_column = "Debit", ', ""),
            "[transactions] fields.amount: debit_column and credit_column must be given together",
        ),
        (
            bp_samples.BANK_TOML.replace('encoding = "latin-1"', 'encoding = "SENTINEL-9f3"'),
            "[detect] encoding: unknown encoding",
        ),
        (
            bp_samples.BANK_TOML.replace('id = "example-bank-csv"', 'id = "Bad_Id-SENTINEL-9f3"'),
            "[blueprint] id: must be lowercase letters, digits and hyphens",
        ),
        (
            bp_samples.BANK_TOML.replace("version = 1", "version = 0"),
            "[blueprint] version:",
        ),
        (
            bp_samples.BANK_TOML.replace('delimiter = ";"', 'delimiter = "SENTINEL-9f3"'),
            "[read] delimiter: must be exactly one character",
        ),
        (
            bp_samples.BANK_TOML.replace(
                "[transactions.fields]", "[transactions.fields]\nbogus = { value = 'x' }"
            ),
            "[transactions.fields] bogus: not a canonical field of transactions",
        ),
        (
            bp_samples.BANK_TOML.replace(
                'produces = ["transactions", "balances"]', 'produces = ["transactions"]'
            ),
            "[balances] section: present but not listed in produces",
        ),
        (
            bp_samples.BANK_TOML.replace("[detect]", '[detect]\nroot_element = "R"'),
            "[detect] root_element: only valid for kind xml",
        ),
        (
            bp_samples.BANK_TOML.replace("[balances]\n", '[balances]\ncontainer = "A"\n'),
            "[balances] container: only valid for kind xml",
        ),
        (
            bp_samples.BANK_TOML.replace(
                'currency     = { value = "CHF" }', 'currency = { attribute = "x" }'
            ),
            "[transactions.fields] currency: attribute is not valid for kind delimited",
        ),
        (
            bp_samples.BANK_TOML.replace(
                'booking_date = { column = "Date" }',
                'booking_date = { column = "Date", sign = "invert" }',
            ),
            "sign only applies to number fields",
        ),
        (
            bp_samples.BANK_TOML.replace(
                'skip_rows_where = { column = "Date", is_empty = true }',
                'skip_rows_where = { column = "Date" }',
            ),
            "[read] skip_rows_where: exactly one of equals, is_empty is required",
        ),
    ],
)
def test_invalid_blueprints_name_file_section_field_without_values(
    bdir: Path, toml: str, expected: str
) -> None:
    write(bdir, "example-bank-csv@1.toml", toml)
    errors = load_errors(bdir)
    joined = "\n".join(errors)
    assert errors and all(line.startswith("example-bank-csv@1.toml: ") for line in errors)
    assert expected in joined, joined
    assert SENTINEL not in joined
    with pytest.raises(BlueprintLoadError) as err:
        BlueprintLoader([bdir])
    assert err.value.errors == errors


def test_xml_kind_rules(bdir: Path) -> None:
    broken = (
        bp_samples.BROKER_TOML.replace('root_element = "Report"\n', "")
        .replace(
            '[account]\ncontainer = "Statements/Statement"\nattribute = "accountId"',
            '[account]\ncolumn = "x"',
        )
        .replace('records = "Cash/CashLine"', "take = 'last_row'")
        .replace("[detect]", "[detect]\nheader_contains = ['a']")
        + "\n[read]\ndelimiter = ';'\n"
    )
    write(bdir, "example-broker-xml@1.toml", broken)
    text = "\n".join(load_errors(bdir))
    for needle in (
        "[read] section: only valid for kind delimited",
        "[detect] header_contains: only valid for kind delimited",
        "[detect] root_element: required for kind xml",
        "[account] column: only valid for kind delimited",
        "[balances] records: required for kind xml",
        "[balances] take: only valid for kind delimited",
    ):
        assert needle in text, text


def test_xml_container_must_match_account_container(bdir: Path) -> None:
    toml = bp_samples.BROKER_TOML.replace(
        '[positions]\ncontainer = "Statements/Statement"', '[positions]\ncontainer = "Other"'
    )
    write(bdir, "example-broker-xml@1.toml", toml)
    assert "[positions] container: must equal [account] container" in "\n".join(load_errors(bdir))


def test_toml_syntax_and_file_name_errors(bdir: Path) -> None:
    write(bdir, "a@1.toml", f"id = {SENTINEL}")
    write(bdir, "no-version.toml", bp_samples.BANK_TOML)
    write(bdir, "example-bank-csv@2.toml", bp_samples.BANK_TOML)  # version mismatch
    write(bdir, "other-id@1.toml", bp_samples.BANK_TOML)  # id mismatch
    (bdir / "bad@1.toml").write_bytes(b"\xff\xfe")
    (bdir / "notes.txt").write_text("ignored")
    joined = "\n".join(load_errors(bdir))
    assert "a@1.toml: TOML syntax error" in joined and SENTINEL not in joined
    assert "no-version.toml: file name must be" in joined
    assert "example-bank-csv@2.toml: [blueprint] id/version: must match the file name" in joined
    assert "other-id@1.toml: [blueprint] id/version: must match the file name" in joined
    assert "bad@1.toml: file is not valid UTF-8" in joined


def test_duplicate_id_and_version_is_an_error(bank_bp: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    write(other, bank_bp.name, bp_samples.BANK_TOML)
    loader = BlueprintLoader([bank_bp.parent, other], strict=False)
    assert loader.errors == [
        "example-bank-csv@1.toml: [blueprint] id/version: duplicate of example-bank-csv@1.toml"
        " in another directory or file"
    ]
    with pytest.raises(BlueprintLoadError):
        BlueprintLoader([bank_bp.parent, other])


def test_model_helpers(bank_bp: Path) -> None:
    bp = Blueprint.model_validate(__import__("tomllib").loads(bp_samples.BANK_TOML))
    assert (bp.id, bp.version, bp.kind) == ("example-bank-csv", 1, "delimited")
    assert [name for name, _ in bp.sections()] == ["transactions", "balances"]
    assert bp.section("positions") is None
    assert bp.validation.min_rows == 1


def versioned(version: int, header: str) -> str:
    return bp_samples.BANK_TOML.replace("version = 1", f"version = {version}").replace(
        'header_contains = ["Date", "Text", "Debit", "Credit", "Balance"]', header
    )


def test_detection_picks_newest_matching_version(bdir: Path, tmp_path: Path) -> None:
    write(bdir, "example-bank-csv@1.toml", versioned(1, 'header_contains = ["Date"]'))
    write(bdir, "example-bank-csv@2.toml", versioned(2, 'header_contains = ["Date", "Extra"]'))
    write(bdir, "example-bank-csv@3.toml", versioned(3, 'header_contains = ["Date", "Value date"]'))
    loader = BlueprintLoader([bdir])
    with_extra = write(tmp_path, "a.csv", "Date;Extra;Text\n", "latin-1")
    plain = write(tmp_path, "b.csv", "Date;Text\n", "latin-1")
    full = write(tmp_path, "c.csv", "Date;Value date\n", "latin-1")
    found = loader.detect(with_extra)
    assert found is not None and found.version == 2
    found = loader.detect(plain)
    assert found is not None and found.version == 1
    found = loader.detect(full)
    assert found is not None and found.version == 3
    both = write(tmp_path, "d.csv", "Date;Extra;Value date\n", "latin-1")
    found = loader.detect(both)
    assert found is not None and found.version == 3


def test_detection_failures_have_reasons(bank_bp: Path, broker_bp: Path, tmp_path: Path) -> None:
    loader = BlueprintLoader([bank_bp.parent])
    bp, reason = loader.detect_with_reason(write(tmp_path, "x.txt", "hello"))
    assert bp is None and "example-bank-csv@1: file name does not match the glob" in reason
    bp, reason = loader.detect_with_reason(write(tmp_path, "x.csv", "A;B\n"))
    assert bp is None and "header lacks the expected columns" in reason
    bp, reason = loader.detect_with_reason(write(tmp_path, "y.xml", "<Other/>"))
    assert bp is None and "root element differs" in reason
    bp, reason = loader.detect_with_reason(
        write(tmp_path, "z.xml", "<Report><Statements/></Report>")
    )
    assert bp is None and "a required path is missing" in reason
    bp, reason = loader.detect_with_reason(write(tmp_path, "w.xml", "<Report"))
    assert bp is None and "not readable as XML" in reason
    (tmp_path / "u.csv").write_bytes(b"\xff")
    ascii_bp = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    assert ascii_bp.detect.encoding == "latin-1"
    empty = BlueprintLoader([])
    assert empty.detect_with_reason(tmp_path / "x.csv") == (
        None,
        "no blueprints are available to match this file",
    )
    assert loader.detect(write(tmp_path, "ok.csv", bp_samples.BANK_CSV, "latin-1")) is not None
    assert loader.detect(write(tmp_path, "ok.xml", bp_samples.BROKER_XML)) is not None


def test_detection_decode_failure_and_ambiguity(bdir: Path, tmp_path: Path) -> None:
    write(bdir, "first-csv@1.toml", bp_samples.BANK_TOML.replace("example-bank-csv", "first-csv"))
    write(bdir, "second-csv@1.toml", bp_samples.BANK_TOML.replace("example-bank-csv", "second-csv"))
    loader = BlueprintLoader([bdir])
    sample = write(tmp_path, "s.csv", bp_samples.BANK_CSV, "latin-1")
    bp, reason = loader.detect_with_reason(sample)
    assert bp is None
    assert reason == "ambiguous: this file matches several blueprints (first-csv, second-csv)"
    utf8 = bp_samples.BANK_TOML.replace('encoding = "latin-1"', 'encoding = "utf-8"')
    write(bdir, "first-csv@1.toml", utf8.replace("example-bank-csv", "first-csv"))
    write(bdir, "second-csv@1.toml", utf8.replace("example-bank-csv", "second-csv"))
    bp, reason = BlueprintLoader([bdir]).detect_with_reason(sample)
    assert bp is None and "cannot decode as utf-8" in reason and SENTINEL not in reason
