"""Review-gate hardening: reasons without file names, read/path validation, footers, warnings."""

from pathlib import Path

import bp_samples
import pytest
from bp_samples import write

from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader
from famfin.blueprints.xml import XmlParser


def errors_of(bdir: Path, toml: str, name: str = "example-bank-csv@1.toml") -> str:
    write(bdir, name, toml)
    return "\n".join(BlueprintLoader([bdir], strict=False).errors)


def test_detection_reasons_never_contain_the_file_name(bank_bp: Path, tmp_path: Path) -> None:
    loader = BlueprintLoader([bank_bp.parent])
    secret = write(tmp_path, "FAKE-0123-statement.txt", "x")
    _, reason = loader.detect_with_reason(secret)
    assert "FAKE-0123" not in reason and reason.startswith("no blueprint matches this file:")


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ('thousands_separator = "\'"', 'thousands_separator = "."', "must differ"),
        ('delimiter = ";"', 'delimiter = "\\""', "delimiter and quotechar must differ"),
        ('delimiter = ";"', 'delimiter = "\\n"', "must not be line breaks"),
        (
            'skip_rows_where = { column = "Date", is_empty = true }',
            'skip_rows_where = { attribute = "x", is_empty = true }',
            "skip_rows_where: use column",
        ),
        (
            "balance_continuity = true",
            "balance_continuity = true\n",
            None,
        ),
    ],
)
def test_read_section_validation(bdir: Path, old: str, new: str, expected: str | None) -> None:
    text = errors_of(bdir, bp_samples.BANK_TOML.replace(old, new))
    if expected is None:
        assert text == ""
    else:
        assert expected in text and "[read]" in text


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('required_paths = ["Statements/Statement"]', 'required_paths = ["Statements[1]"]'),
        ('required_paths = ["Statements/Statement"]', 'required_paths = ["//Statement"]'),
        ('records = "Positions/Position"', 'records = "Positions/*"'),
        (
            'attribute = "accountId"\n\n[positions]',
            'attribute = "accountId"\ncontainer = "A"\n\n[positions]',
        ),
        ('{ attribute = "symbol" }', '{ path = "Child[@a]" }'),
        ('equals = "BASE_SUMMARY"', 'equals = "BASE_SUMMARY", path = "x y"'),
        ('root_element = "Report"', 'root_element = "Rep ort"'),
    ],
)
def test_xml_paths_are_validated_in_the_model(bdir: Path, old: str, new: str) -> None:
    toml = bp_samples.BROKER_TOML.replace(old, new)
    assert toml != bp_samples.BROKER_TOML
    text = errors_of(bdir, toml, "example-broker-xml@1.toml")
    assert text, "expected a validation error"
    assert all(line.startswith("example-broker-xml@1.toml: ") for line in text.split("\n"))


def test_xml_path_error_message(bdir: Path) -> None:
    toml = bp_samples.BROKER_TOML.replace('records = "Positions/Position"', 'records = "A[1]"')
    assert "[positions] records: must be tag names separated by '/'" in errors_of(
        bdir, toml, "example-broker-xml@1.toml"
    )


def test_bad_blueprint_does_not_break_detection_of_others(bank_bp: Path, tmp_path: Path) -> None:
    loader = BlueprintLoader([bank_bp.parent])
    bad = loader.newest("example-bank-csv")
    # Simulate a blueprint that slipped past the model: delimiter == quotechar raises in csv.
    odd = bad.model_copy(update={"read": bad.read_options.model_copy(update={"quotechar": ";"})})
    from famfin.blueprints.loader import _mismatch

    sample = write(tmp_path, "a.csv", bp_samples.BANK_CSV, "latin-1")
    assert _mismatch(odd, sample) in (None, "not a readable delimited file")


def test_xml_runtime_path_errors_are_named(broker_bp: Path, tmp_path: Path) -> None:
    bp = BlueprintLoader([broker_bp.parent]).newest("example-broker-xml")
    section = bp.positions
    assert section is not None
    bad_section = section.model_copy(update={"records": "A[1"})
    odd = bp.model_copy(update={"positions": bad_section})
    sample = write(tmp_path, "r.xml", bp_samples.BROKER_XML)
    with pytest.raises(ValueError, match=r"\[positions\] records: invalid element path"):
        XmlParser().parse(sample, odd)
    bad_section = section.model_copy(update={"container": "A[1"})
    odd = bp.model_copy(update={"positions": bad_section})
    with pytest.raises(ValueError, match=r"\[positions\] container: invalid element path"):
        XmlParser().parse(sample, odd)
    fields = dict(section.fields)
    fields["symbol"] = fields["symbol"].model_copy(update={"attribute": None, "path": "A[1"})
    odd = bp.model_copy(update={"positions": section.model_copy(update={"fields": fields})})
    with pytest.raises(ValueError, match=r"record 1: field symbol: invalid element path"):
        XmlParser().parse(sample, odd)


def test_skip_footer_rows_ignores_trailing_empty_rows(bdir: Path, tmp_path: Path) -> None:
    toml = bp_samples.BANK_TOML.replace(
        "header_row = 1", "header_row = 1\nskip_footer_rows = 1"
    ).replace("balance_continuity = true", "balance_continuity = false")
    write(bdir, "example-bank-csv@1.toml", toml)
    bp = BlueprintLoader([bdir]).newest("example-bank-csv")
    csv_text = bp_samples.BANK_CSV + ";;;;;;;\n" + "\n"
    result = DelimitedParser().parse(write(tmp_path, "f.csv", csv_text, "latin-1"), bp)
    # the footer row is the real last data row: only the salary row is dropped
    assert [t.description for t in result.transactions] == ["Großmarkt Müller", "Kiosk"]


def test_balance_continuity_requires_take(bdir: Path) -> None:
    toml = bp_samples.BANK_TOML.replace('take = "last_row_per_day"\n', "")
    assert "[validate] balance_continuity: requires take on [balances]" in errors_of(bdir, toml)
    head, _, rest = bp_samples.BANK_TOML.partition("[transactions.fields]")
    tail = "[balances]" + rest.partition("[balances]")[2]
    no_txn = (
        (head + tail)
        .replace('produces = ["transactions", "balances"]', 'produces = ["balances"]')
        .replace('"booking_date", "amount", "description"', '"as_of"')
    )
    assert "needs transactions and balances" in errors_of(bdir, no_txn)


def test_continuity_uses_last_balance_per_day(bdir: Path, tmp_path: Path) -> None:
    # take is "last_row" per day via the interpreter; two same-day rows must not break the check.
    toml = bp_samples.BANK_TOML
    write(bdir, "example-bank-csv@1.toml", toml)
    bp = BlueprintLoader([bdir]).newest("example-bank-csv")
    result = DelimitedParser().parse(write(tmp_path, "g.csv", bp_samples.BANK_CSV, "latin-1"), bp)
    from famfin.blueprints.validation import validate_result

    result.balances.insert(0, result.balances[0])  # duplicate day: the last one wins
    validate_result(bp, result)


POSITIONS_TOML = """
[blueprint]
id = "pos-csv"
version = 1
kind = "delimited"
produces = ["positions"]
[detect]
[account]
alias = "a"
[positions.fields]
as_of = { column = "D" }
symbol = { column = "S" }
asset_class = { column = "K", optional = true }
currency = { value = "CHF" }
quantity = { column = "Q" }
price = { column = "P" }
market_value = { column = "V" }
"""


def test_unknown_or_empty_asset_class_warns_without_value(bdir: Path, tmp_path: Path) -> None:
    write(bdir, "pos-csv@1.toml", POSITIONS_TOML)
    bp = BlueprintLoader([bdir]).newest("pos-csv")
    csv_text = (
        "D,S,K,Q,P,V\n"
        "2024-01-01,A,STK,1,2,2\n"
        "2024-01-01,B,SENTINEL-9f3,1,2,2\n"
        "2024-01-01,C,,1,2,2\n"
    )
    result = DelimitedParser().parse(write(tmp_path, "p.csv", csv_text), bp)
    assert [p.instrument.asset_class.value for p in result.positions] == ["STK", "OTHER", "OTHER"]
    tail = "field asset_class: empty or unknown, mapped to OTHER"
    assert result.warnings == [
        f"pos-csv@1: [positions] record 3: {tail}",
        f"pos-csv@1: [positions] record 4: {tail}",
    ]
    assert all("SENTINEL" not in w for w in result.warnings)


def test_xml_asset_class_warning_names_record(broker_bp: Path, tmp_path: Path) -> None:
    bp = BlueprintLoader([broker_bp.parent]).newest("example-broker-xml")
    result = XmlParser().parse(write(tmp_path, "r.xml", bp_samples.BROKER_XML), bp)
    assert result.warnings == [
        "example-broker-xml@1: [positions] record 3: field asset_class: "
        "empty or unknown, mapped to OTHER"
    ]


def test_xml_dtd_is_forbidden_even_without_entities(broker_bp: Path, tmp_path: Path) -> None:
    bp = BlueprintLoader([broker_bp.parent]).newest("example-broker-xml")
    xml = "<!DOCTYPE Report []>" + bp_samples.BROKER_XML
    with pytest.raises(ValueError, match="forbidden XML construct"):
        XmlParser().parse(write(tmp_path, "d.xml", xml), bp)
