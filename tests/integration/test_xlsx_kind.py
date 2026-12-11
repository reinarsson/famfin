from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from typer.testing import CliRunner
from xlsx_helpers import (
    ACTIVITY_HEADER,
    KEY_VALUE_TOML,
    SENTINEL,
    STATEMENT_TOML,
    load,
    make_workbook,
    statement,
    summary_rows,
)

from famfin.app.registry import ParserRegistry
from famfin.blueprints import xlsx as xlsx_module
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader, load_blueprint_file
from famfin.blueprints.model import FieldMapping, Read
from famfin.blueprints.records import FieldError
from famfin.blueprints.xlsx import XlsxParser, convert_cell
from famfin.blueprints.xml import XmlParser
from famfin.cli.main import app

runner = CliRunner()


@pytest.fixture
def bp(tmp_path: Path) -> Any:
    return load(tmp_path / "bps", "example-sheet-statement", STATEMENT_TOML)


def parse(tmp_path: Path, bp: Any, **kwargs: Any) -> Any:
    return XlsxParser().parse(statement(tmp_path / "in.xlsx", **kwargs), bp)


def errors_for(tmp_path: Path, toml: str) -> str:
    path = tmp_path / "x@1.toml"
    path.write_text(toml.replace("example-sheet-statement", "x"), encoding="utf-8")
    blueprint, errors = load_blueprint_file(path)
    assert blueprint is None
    return "\n".join(errors)


def test_parse_table_and_cross_sheet_balance_yields_canonical_rows(tmp_path: Path, bp: Any) -> None:
    result = parse(tmp_path, bp)
    assert [(t.booking_date, t.amount.amount, t.amount.currency) for t in result.transactions] == [
        (date(2026, 12, 1), Decimal(100), "USD"),
        (date(2026, 12, 2), Decimal("-0.500000"), "USD"),
    ]
    assert [t.description for t in result.transactions] == ["Top up", "Monthly"]
    assert [t.reference for t in result.transactions] == [None, "R2"]
    (balance,) = result.balances
    assert (balance.as_of, balance.balance.amount) == (date(2026, 12, 10), Decimal("99.5"))
    assert result.account_identifiers == {"acct-1": "FAKE-0042"}


def test_parse_key_value_layout_yields_one_record(tmp_path: Path) -> None:
    blueprint = load(tmp_path / "bps", "example-sheet-summary", KEY_VALUE_TOML)
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx"), blueprint)
    (balance,) = result.balances
    assert balance.balance.amount == Decimal("1234.500000")
    assert str(balance.balance.amount) == "1234.500000"
    assert balance.as_of == date(2026, 12, 10) and result.account_aliases == {"acct-1": "main"}


def test_parse_float_cells_quantize_without_float_noise(tmp_path: Path, bp: Any) -> None:
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", 0.1 + 0.2, None, 7]]
    result = parse(tmp_path, bp, activity=activity)
    assert str(result.transactions[0].amount.amount) == "0.300000"
    assert str(result.balances[0].balance.amount) == "7"


def test_parse_text_numbers_handle_null_brackets_and_thousands(tmp_path: Path, bp: Any) -> None:
    activity = [
        ACTIVITY_HEADER,
        ["01/12/2026 10:00:00", "Fee", "a", "(1,234.50)", None, "2,000.25"],
        ["02/12/2026 10:00:00", "Fee", "b", "1,000", "-", "-"],
    ]
    with pytest.raises(ValueError, match="row 3: field balance"):
        parse(tmp_path, bp, activity=activity)
    result = parse(tmp_path, bp, activity=activity[:2])
    assert result.transactions[0].amount.amount == Decimal("-1234.50")
    assert result.balances[0].balance.amount == Decimal("2000.25")


def test_parse_null_value_in_optional_field_is_empty(tmp_path: Path, bp: Any) -> None:
    result = parse(tmp_path, bp)
    assert result.transactions[0].reference is None


def test_parse_bool_cell_in_number_field_is_rejected(tmp_path: Path, bp: Any) -> None:
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", True, None, 1]]
    with pytest.raises(ValueError, match="row 2: field amount: boolean cell"):
        parse(tmp_path, bp, activity=activity)


def test_parse_date_cells_and_text_dates_both_work(tmp_path: Path, bp: Any) -> None:
    activity = [
        ACTIVITY_HEADER,
        [datetime(2026, 12, 1, 8, 30), "Fee", "x", 1, None, 1],
        [date(2026, 12, 2), "Fee", "x", 1, None, 2],
        ["03/12/2026 00:00:00", "Fee", "x", 1, None, 3],
    ]
    result = parse(tmp_path, bp, activity=activity)
    assert [t.booking_date.day for t in result.transactions] == [1, 2, 3]


def test_parse_date_field_with_number_cell_is_rejected(tmp_path: Path, bp: Any) -> None:
    activity = [ACTIVITY_HEADER, [45000, "Fee", "x", 1, None, 1]]
    with pytest.raises(ValueError, match="field booking_date: cell type"):
        parse(tmp_path, bp, activity=activity)


def test_parse_int_and_numeric_text_field_cells(tmp_path: Path, bp: Any) -> None:
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", 5, 12345, 5]]
    result = parse(tmp_path, bp, activity=activity)
    assert result.transactions[0].amount.amount == Decimal(5)
    assert result.transactions[0].reference == "12345"


def test_parse_duplicate_mapped_label_is_error_but_unmapped_is_fine(
    tmp_path: Path, bp: Any
) -> None:
    parse(tmp_path, bp)  # "Name" occurs twice in the default summary and is not mapped
    summary = [*summary_rows(), ["Currency", "EUR"]]
    with pytest.raises(ValueError, match="label 'Currency' occurs more than once"):
        parse(tmp_path, bp, summary=summary)


def test_parse_missing_sheet_label_and_column_name_what_is_missing(tmp_path: Path, bp: Any) -> None:
    path = make_workbook(tmp_path / "a.xlsx", {"Summary": summary_rows()})
    with pytest.raises(ValueError, match="sheet 'Activity' not found"):
        XlsxParser().parse(path, bp)
    with pytest.raises(ValueError, match="label 'Username' not found"):
        parse(tmp_path, bp, summary=[["Other", "x"]])
    no_amount = [["Date", "Type", "Amount2", "Balance"], ["01/12/2026 10:00:00", "Fee", 1, 1]]
    with pytest.raises(ValueError, match="header row not found"):
        parse(tmp_path, bp, activity=no_amount)
    no_column = [["Date", "Type", "Amount", "Balance"], ["01/12/2026 10:00:00", "Fee", 1, 1]]
    result = parse(tmp_path, bp, activity=no_column)  # Details and Ref are optional
    assert result.transactions[0].description == ""
    no_balance_col = [["Date", "Type", "Amount", "Bal"], ["01/12/2026 10:00:00", "Fee", 1, 1]]
    with pytest.raises(ValueError, match="header row not found"):
        parse(tmp_path, bp, activity=no_balance_col)


def test_parse_missing_mapped_column_names_sheet_and_column(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace('column = "Amount" }', 'column = "Missing" }')
    blueprint = load(tmp_path / "bps", "example-sheet-statement", toml)
    with pytest.raises(ValueError, match=r"sheet 'Activity': field amount: column 'Missing'"):
        XlsxParser().parse(statement(tmp_path / "in.xlsx"), blueprint)


def test_parse_errors_never_contain_cell_values(tmp_path: Path, bp: Any) -> None:
    bad_cells = [
        [ACTIVITY_HEADER, [SENTINEL, "Fee", "x", 1, None, 1]],
        [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", SENTINEL, None, 1]],
        [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", 1, None, f"({SENTINEL})"]],
    ]
    for activity in bad_cells:
        with pytest.raises(ValueError) as caught:
            parse(tmp_path, bp, activity=activity)
        assert SENTINEL not in str(caught.value)
    with pytest.raises(ValueError) as caught:
        parse(tmp_path, bp, summary=summary_rows(Username=SENTINEL, **{"End Date": SENTINEL}))
    assert SENTINEL not in str(caught.value)
    corrupt = tmp_path / "bad.xlsx"
    corrupt.write_bytes(SENTINEL.encode())
    with pytest.raises(ValueError) as caught:
        XlsxParser().parse(corrupt, bp)
    assert SENTINEL not in str(caught.value) and "example-sheet-statement@1" in str(caught.value)


def test_parse_empty_account_identifier_is_error(tmp_path: Path, bp: Any) -> None:
    with pytest.raises(ValueError, match="identifier is empty"):
        parse(tmp_path, bp, summary=summary_rows(Username="-"))


def test_parse_too_large_file_is_refused(
    tmp_path: Path, bp: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(xlsx_module, "MAX_XLSX_BYTES", 10)
    with pytest.raises(ValueError, match="larger than"):
        parse(tmp_path, bp)


def test_parse_zip_bomb_guard_refuses_inflated_archive(
    tmp_path: Path, bp: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(xlsx_module, "MAX_XLSX_UNCOMPRESSED_BYTES", 10)
    with pytest.raises(ValueError, match="expands beyond"):
        parse(tmp_path, bp)


def test_parse_empty_leading_rows_keep_row_numbers(tmp_path: Path, bp: Any) -> None:
    activity = [[], [], ACTIVITY_HEADER, ["bad", "Fee", "x", 1, None, 1]]
    with pytest.raises(ValueError, match=r"\[transactions\] sheet .Activity. row 4"):
        parse(tmp_path, bp, activity=activity)


def test_load_workbook_openpyxl_defusedxml_is_active() -> None:
    assert openpyxl.DEFUSEDXML is True


def test_detect_required_sheets_match_and_mismatch_report_reason(tmp_path: Path, bp: Any) -> None:
    loader = BlueprintLoader([bp_dir(tmp_path)], include_builtin=False)
    good = statement(tmp_path / "ok.xlsx")
    assert loader.detect(good) is not None
    missing = make_workbook(tmp_path / "m.xlsx", {"Summary": summary_rows()})
    found, reason = loader.detect_with_reason(missing)
    assert found is None and "a required sheet is missing" in reason
    other = statement(tmp_path / "ok.dat")
    assert "file name does not match the glob" in loader.detect_with_reason(other)[1]
    corrupt = tmp_path / "bad.xlsx"
    corrupt.write_bytes(b"not a zip")
    assert "not a readable xlsx workbook" in loader.detect_with_reason(corrupt)[1]


def bp_dir(tmp_path: Path) -> Path:
    return tmp_path / "bps"


def test_blueprints_schema_includes_xlsx_kind() -> None:
    result = runner.invoke(app, ["blueprints", "schema"])
    assert result.exit_code == 0
    schema = json.loads(result.stdout)
    assert "xlsx" in json.dumps(schema["$defs"]["BlueprintMeta"]["properties"]["kind"])
    assert "required_sheets" in schema["$defs"]["Detect"]["properties"]


def test_registry_get_xlsx_blueprint_returns_xlsx_parser(bp: Any) -> None:
    registry = ParserRegistry([DelimitedParser(), XmlParser(), XlsxParser()])
    assert isinstance(registry.get(bp), XlsxParser)
    assert not DelimitedParser().can_parse(bp) and not XmlParser().can_parse(bp)


def test_blueprints_test_xlsx_sample_prints_canonical_json(tmp_path: Path, bp: Any) -> None:
    sample = statement(tmp_path / "s.xlsx")
    result = runner.invoke(
        app,
        ["blueprints", "test", "example-sheet-statement", "--dir", str(bp_dir(tmp_path)),
         "--file", str(sample)],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["balances"]


WRONG_KIND_CASES = [
    ('kind = "xlsx"', 'kind = "delimited"', "[detect] required_sheets: only valid for kind xlsx"),
    ('header_contains = ["Date", "Type", "Amount"]', "", "header_contains: required for layout"),
    (
        'layout = "table"\nheader_contains = ["Date", "Type"',
        'layout = "key_value"\nheader_contains = ["Date", "Type"',
        "header_contains: only valid for layout table",
    ),
    (
        'sheet = "Activity"\nlayout = "table"\nheader_contains = ["Date", "Type"',
        'layout = "table"\nheader_contains = ["Date", "Type"',
        "sheet: required for kind xlsx",
    ),
    ('take = "last_row"', 'take = "last_row_per_day"', "take: xlsx supports only last_row"),
    (
        'column = "Balance" }',
        'label = "Balance" }',
        "label is not valid for kind xlsx layout table",
    ),
    (
        '[read]\nnull_values = ["-"]',
        '[read]\ndelimiter = ";"\nnull_values = ["-"]',
        "[read] delimiter: only valid for kind delimited",
    ),
    (
        'sheet = "Summary"\nlabel = "Username"',
        'column = "Username"',
        "[account] column: not valid for kind xlsx",
    ),
    (
        'sheet = "Summary"\nlabel = "Username"',
        'sheet = "Summary"',
        "exactly one of column, attribute, alias, sheet+label",
    ),
    ('{ sheet = "Summary", label = "End Date" }', '{ sheet = "Summary" }', "exactly one of column"),
]


@pytest.mark.parametrize(("old", "new", "message"), WRONG_KIND_CASES)
def test_blueprint_wrong_kind_or_layout_key_is_rejected(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    assert old in STATEMENT_TOML
    assert message in errors_for(tmp_path, STATEMENT_TOML.replace(old, new, 1))


def test_blueprint_xlsx_read_key_in_delimited_is_rejected(tmp_path: Path) -> None:
    from bp_samples import BANK_TOML

    text = errors_for(
        tmp_path,
        BANK_TOML.replace("example-bank-csv", "example-sheet-statement").replace(
            'delimiter = ";"', 'delimiter = ";"\nnull_values = ["-"]'
        ),
    )
    assert "[read] null_values: only valid for kind xlsx" in text


def test_blueprint_key_value_table_only_keys_are_rejected(tmp_path: Path) -> None:
    toml = KEY_VALUE_TOML.replace(
        'layout = "key_value"', 'layout = "key_value"\ntake = "last_row"\nheader_contains = ["a"]'
    )
    text = errors_for(tmp_path, toml.replace("example-sheet-summary", "x"))
    assert "[balances] take: only valid for layout table" in text
    assert "[balances] header_contains: only valid for layout table" in text


def test_read_options_thousands_separator_defaults_to_empty(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace('thousands_separator = ","\n', "")
    blueprint = load(tmp_path / "bps", "example-sheet-statement", toml)
    assert blueprint.read_options.thousands_separator == ""
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", "1,50", None, 1]]
    with pytest.raises(ValueError, match="field amount: not a valid number"):
        XlsxParser().parse(statement(tmp_path / "in.xlsx", activity=activity), blueprint)


def rewrite_member(path: Path, member: str, change: Any) -> None:
    import zipfile

    with zipfile.ZipFile(path) as source:
        items = [(info, source.read(info.filename)) for info in source.infolist()]
    with zipfile.ZipFile(path, "w") as target:
        for info, data in items:
            target.writestr(info, change(data) if info.filename == member else data)


def test_parse_comma_decimal_separator_reads_text_numbers(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace(
        'thousands_separator = ","', 'decimal_separator = ","\nthousands_separator = "."'
    )
    blueprint = load(tmp_path / "bps", "example-sheet-statement", toml)
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", "1.234,50", None, "2,25"]]
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx", activity=activity), blueprint)
    assert result.transactions[0].amount.amount == Decimal("1234.50")


def test_blueprint_equal_explicit_separators_are_rejected(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace(
        'thousands_separator = ","',
        'decimal_separator = ","\nthousands_separator = ","',
    )
    assert "must differ" in errors_for(tmp_path, toml)


def test_parse_stale_stored_dimension_does_not_truncate_rows(tmp_path: Path, bp: Any) -> None:
    path = statement(tmp_path / "in.xlsx")

    def shrink(data: bytes) -> bytes:
        import re

        return re.sub(rb'<dimension ref="[^"]*"', b'<dimension ref="A1"', data)

    rewrite_member(path, "xl/worksheets/sheet2.xml", shrink)
    assert len(XlsxParser().parse(path, bp).transactions) == 2


def test_parse_numeric_cells_in_text_fields_and_account_identifier(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace('reference    = { column = "Ref", optional = true }', "")
    toml = toml.replace(
        'description  = { column = "Details", optional = true, strip = true }',
        'description  = { column = "Details", optional = true, strip = true }\n'
        'reference    = { column = "Ref", optional = true }',
    )
    blueprint = load(tmp_path / "bps", "example-sheet-statement", toml)
    rows = [
        ACTIVITY_HEADER,
        ["01/12/2026 10:00:00", "Fee", "x", 1, 12345678.0, 1],
        ["02/12/2026 10:00:00", "Fee", "x", 1, 1.5, 1],
        ["03/12/2026 10:00:00", "Fee", "x", 1, 7, 1],
    ]
    result = XlsxParser().parse(
        statement(tmp_path / "in.xlsx", summary=summary_rows(Username=87654321.0), activity=rows),
        blueprint,
    )
    assert [t.reference for t in result.transactions] == ["12345678", "1.5", "7"]
    assert result.account_identifiers == {"acct-1": "87654321"}


def test_parse_label_blank_value_cell_takes_next_non_empty_cell(tmp_path: Path) -> None:
    blueprint = load(tmp_path / "bps", "example-sheet-summary", KEY_VALUE_TOML)
    summary = summary_rows(**{"Ending Equity": None})
    summary[-1] = ["Ending Equity", None, "", 42]
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx", summary=summary), blueprint)
    assert result.balances[0].balance.amount == Decimal(42)


def test_parse_label_without_value_errors_or_is_none_when_optional(tmp_path: Path) -> None:
    blueprint = load(tmp_path / "bps", "example-sheet-summary", KEY_VALUE_TOML)
    summary = summary_rows(**{"Ending Equity": None})
    with pytest.raises(ValueError, match="label 'Ending Equity' has no value"):
        XlsxParser().parse(statement(tmp_path / "in.xlsx", summary=summary), blueprint)
    optional = KEY_VALUE_TOML.replace(
        '{ label = "Ending Equity" }', '{ label = "Ending Equity", optional = true }'
    )
    relaxed = load(tmp_path / "b2", "example-sheet-summary", optional)
    with pytest.raises(ValueError, match="balance: required value is missing"):
        XlsxParser().parse(statement(tmp_path / "in2.xlsx", summary=summary), relaxed)


def test_parse_optional_label_missing_gives_none_while_required_fails(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace(
        'reference    = { column = "Ref", optional = true }',
        'reference    = { sheet = "Summary", label = "Memo", optional = true }',
    )
    blueprint = load(tmp_path / "bps", "example-sheet-statement", toml)
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx"), blueprint)
    assert result.transactions[0].reference is None
    duplicated = [*summary_rows(), ["Memo", "a"], ["Memo", "b"]]
    with pytest.raises(ValueError, match="label 'Memo' occurs more than once"):
        XlsxParser().parse(statement(tmp_path / "d.xlsx", summary=duplicated), blueprint)
    required = toml.replace(", optional = true }", " }")
    strict = load(tmp_path / "b3", "example-sheet-statement", required)
    with pytest.raises(ValueError, match="sheet 'Summary': label 'Memo' not found"):
        XlsxParser().parse(statement(tmp_path / "r.xlsx"), strict)


def test_parse_truncated_sheet_xml_gives_clean_error(tmp_path: Path, bp: Any) -> None:
    path = statement(tmp_path / "in.xlsx")
    rewrite_member(path, "xl/worksheets/sheet2.xml", lambda data: data[: len(data) // 2])
    with pytest.raises(ValueError, match="not a readable xlsx workbook") as caught:
        XlsxParser().parse(path, bp)
    assert "example-sheet-statement@1" in str(caught.value)
    result = runner.invoke(
        app,
        [
            "blueprints",
            "test",
            "example-sheet-statement",
            "--dir",
            str(bp_dir(tmp_path)),
            "--file",
            str(path),
        ],
    )
    assert result.exit_code == 1 and "not a readable xlsx workbook" in result.output


def variant(tmp_path: Path, old: str, new: str, name: str = "v") -> Any:
    assert old in STATEMENT_TOML
    return load(tmp_path / name, "example-sheet-statement", STATEMENT_TOML.replace(old, new, 1))


ONE_ROW = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", " x ", 1.255, None, 1]]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_convert_cell_non_finite_number_is_rejected(bad: float) -> None:
    # openpyxl cannot write these, so the conversion is exercised directly.
    mapping = FieldMapping(column="Amount")
    with pytest.raises(FieldError, match="not a valid number"):
        convert_cell("amount", mapping, bad, Read())


def test_blueprint_required_sheets_must_be_listed_and_cover_references(tmp_path: Path) -> None:
    empty = STATEMENT_TOML.replace('required_sheets = ["Summary", "Activity"]', "")
    assert "[detect] required_sheets: required for kind xlsx" in errors_for(tmp_path, empty)
    partial = STATEMENT_TOML.replace('["Summary", "Activity"]', '["Activity"]')
    text = errors_for(tmp_path, partial)
    assert "[account] sheet: 'Summary' is not in [detect] required_sheets" in text
    assert "[transactions.fields] currency: sheet 'Summary' is not in" in text
    other = STATEMENT_TOML.replace('sheet = "Activity"\nlayout', 'sheet = "Elsewhere"\nlayout', 1)
    assert "[transactions] sheet: 'Elsewhere' is not in" in errors_for(tmp_path, other)


def test_detect_unrelated_workbook_under_any_glob_is_not_matched(tmp_path: Path) -> None:
    variant(tmp_path, 'filename_glob = "*.xlsx"', 'filename_glob = "*"', "bps")
    loader = BlueprintLoader([tmp_path / "bps"], include_builtin=False)
    unrelated = make_workbook(tmp_path / "other.xlsx", {"Notes": [["a", "b"]]})
    assert loader.detect(unrelated) is None
    assert loader.detect(statement(tmp_path / "ok.xlsx")) is not None


def test_detect_two_matching_xlsx_blueprints_are_ambiguous(tmp_path: Path) -> None:
    directory = tmp_path / "bps"
    load(directory, "first-sheet", STATEMENT_TOML.replace("example-sheet-statement", "first-sheet"))
    load(
        directory, "second-sheet", STATEMENT_TOML.replace("example-sheet-statement", "second-sheet")
    )
    loader = BlueprintLoader([directory], include_builtin=False)
    found, reason = loader.detect_with_reason(statement(tmp_path / "in.xlsx"))
    assert found is None and reason.startswith("ambiguous")


def test_parse_duplicate_mapped_header_is_error_but_unmapped_is_fine(
    tmp_path: Path, bp: Any
) -> None:
    unmapped = [
        [*ACTIVITY_HEADER, "Extra", "Extra"],
        ["01/12/2026 10:00:00", "Fee", "x", 1, 0, 1, 8, 9],
    ]
    assert len(parse(tmp_path, bp, activity=unmapped).transactions) == 1
    mapped = [[*ACTIVITY_HEADER, "Amount"], ["01/12/2026 10:00:00", "Fee", "x", 1, 0, 1, 9]]
    with pytest.raises(ValueError, match="sheet 'Activity': header 'Amount' occurs more than"):
        parse(tmp_path, bp, activity=mapped)


def test_blueprint_decimals_above_cap_is_rejected(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace('null_values = ["-"]', 'null_values = ["-"]\ndecimals = 19')
    assert "less than or equal to 18" in errors_for(tmp_path, toml)
    ok = STATEMENT_TOML.replace('null_values = ["-"]', 'null_values = ["-"]\ndecimals = 18')
    assert load(tmp_path / "ok", "example-sheet-statement", ok).read_options.decimals == 18


def test_parse_table_row_error_names_sheet_and_row(tmp_path: Path, bp: Any) -> None:
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", "oops", None, 1]]
    with pytest.raises(ValueError, match=r"\[transactions\] sheet 'Activity' row 2: field amount"):
        parse(tmp_path, bp, activity=activity)


def test_parse_sign_invert_flips_numeric_and_text_amounts(tmp_path: Path) -> None:
    blueprint = variant(tmp_path, 'amount       = { column = "Amount" }',
                        'amount       = { column = "Amount", sign = "invert" }')  # fmt: skip
    activity = [
        ACTIVITY_HEADER,
        ["01/12/2026 10:00:00", "Fee", "x", 5, None, 1],
        ["02/12/2026 10:00:00", "Fee", "x", "(2.50)", None, 1],
    ]
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx", activity=activity), blueprint)
    assert [t.amount.amount for t in result.transactions] == [Decimal(-5), Decimal("2.50")]


def test_parse_skip_where_is_empty_drops_rows_with_empty_cell(tmp_path: Path) -> None:
    blueprint = variant(tmp_path, 'skip_where = { column = "Type", equals = "Total" }',
                        'skip_where = { column = "Details", is_empty = true }')  # fmt: skip
    activity = [
        ACTIVITY_HEADER,
        ["01/12/2026 10:00:00", "Fee", "kept", 1, None, 1],
        ["02/12/2026 10:00:00", "Fee", None, 2, None, 2],
        ["03/12/2026 10:00:00", "Fee", "  ", 3, None, 3],
    ]
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx", activity=activity), blueprint)
    assert [t.amount.amount for t in result.transactions] == [Decimal(1)]


def test_parse_decimals_option_sets_quantize_scale(tmp_path: Path) -> None:
    blueprint = variant(tmp_path, 'null_values = ["-"]', 'null_values = ["-"]\ndecimals = 2')
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx", activity=ONE_ROW), blueprint)
    assert result.transactions[0].amount.amount == Decimal("1.26")  # half-even on repr 1.255
    zero = variant(tmp_path, 'null_values = ["-"]', 'null_values = ["-"]\ndecimals = 0', "z")
    again = XlsxParser().parse(statement(tmp_path / "z.xlsx", activity=ONE_ROW), zero)
    assert str(again.transactions[0].amount.amount) == "1"


def test_parse_brackets_without_option_fail_as_invalid_number(tmp_path: Path) -> None:
    blueprint = variant(tmp_path, "negative_brackets = true", "negative_brackets = false")
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", "x", "(1.00)", None, 1]]
    with pytest.raises(ValueError, match="field amount: not a valid number"):
        XlsxParser().parse(statement(tmp_path / "in.xlsx", activity=activity), blueprint)


def test_parse_strip_trims_text_but_plain_text_keeps_whitespace(tmp_path: Path) -> None:
    stripping = 'description  = { column = "Details", optional = true, strip = true }'
    bp_strip = variant(tmp_path, stripping, 'description  = { column = "Details" }', "plain")
    activity = [ACTIVITY_HEADER, ["01/12/2026 10:00:00", "Fee", " x ", 1, None, 1]]
    plain = XlsxParser().parse(statement(tmp_path / "a.xlsx", activity=activity), bp_strip)
    assert plain.transactions[0].description == " x "
    stripped = XlsxParser().parse(
        statement(tmp_path / "b.xlsx", activity=activity),
        load(tmp_path / "s", "example-sheet-statement", STATEMENT_TOML),
    )
    assert stripped.transactions[0].description == "x"


def test_parse_key_value_section_reads_cross_sheet_label(tmp_path: Path) -> None:
    toml = KEY_VALUE_TOML.replace(
        'currency = { label = "Currency" }',
        'currency = { sheet = "Other", label = "Ccy" }',
    ).replace('["Summary"]', '["Summary", "Other"]')
    blueprint = load(tmp_path / "bps", "example-sheet-summary", toml)
    path = make_workbook(
        tmp_path / "in.xlsx", {"Summary": summary_rows(), "Other": [["Ccy", "EUR"]]}
    )
    assert XlsxParser().parse(path, blueprint).balances[0].balance.currency == "EUR"
    missing = make_workbook(tmp_path / "m.xlsx", {"Summary": summary_rows(), "Other": [["x", 1]]})
    with pytest.raises(ValueError, match="sheet 'Other': label 'Ccy' not found"):
        XlsxParser().parse(missing, blueprint)


def test_parse_per_field_decimals_override_keeps_precise_rate(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace(
        'reference    = { column = "Ref", optional = true }',
        'reference    = { column = "Ref", optional = true }\n'
        'original_amount = { column = "Rate", decimals = 8 }\n'
        'original_currency = { value = "EUR" }',
    )
    blueprint = load(tmp_path / "bps", "example-sheet-statement", toml)
    activity = [
        [*ACTIVITY_HEADER, "Rate"],
        ["01/12/2026 10:00:00", "Fee", "x", 1.0000009, None, 1, 0.00634521],
    ]
    result = XlsxParser().parse(statement(tmp_path / "in.xlsx", activity=activity), blueprint)
    (tx,) = result.transactions
    assert tx.original_amount is not None
    assert str(tx.original_amount.amount) == "0.00634521"
    assert str(tx.amount.amount) == "1.000001"  # the read default still rounds to 6


def test_blueprint_field_decimals_outside_range_or_wrong_field_is_rejected(tmp_path: Path) -> None:
    toml = STATEMENT_TOML.replace(
        'amount       = { column = "Amount" }', 'amount = { column = "Amount", decimals = 19 }'
    )
    assert "less than or equal to 18" in errors_for(tmp_path, toml)
    text_field = STATEMENT_TOML.replace(
        'description  = { column = "Details", optional = true, strip = true }',
        'description  = { column = "Details", decimals = 2 }',
    )
    assert "decimals only applies to number fields of kind xlsx" in errors_for(tmp_path, text_field)


def test_open_workbook_defusedxml_disabled_is_refused(
    tmp_path: Path, bp: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = statement(tmp_path / "in.xlsx")
    monkeypatch.setattr(openpyxl, "DEFUSEDXML", False)
    with pytest.raises(ValueError, match="requires defusedxml") as caught:
        XlsxParser().parse(path, bp)
    assert "example-sheet-statement@1" in str(caught.value)
    loader = BlueprintLoader([bp_dir(tmp_path)], include_builtin=False)
    assert "requires defusedxml" in loader.detect_with_reason(path)[1]
