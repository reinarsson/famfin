from __future__ import annotations

import json
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import bp_samples
import pytest
from bp_samples import write
from import_helpers import FAMFIN_TOML, run
from xlsx_helpers import STATEMENT_TOML, make_workbook

from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.app.import_service import _snapshot_coverage
from famfin.blueprints.canonical import to_canonical, to_json
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader, load_blueprint_file
from famfin.blueprints.xlsx import XlsxParser
from famfin.domain.model import (
    AccountValuation,
    BalanceSnapshot,
    SnapshotCoverage,
    SnapshotKind,
)
from famfin.domain.money import Money

# Fictional data only: a broker without per-instrument positions exports one total per account.
VALUATION_TOML = """
[blueprint]
id = "example-sheet-valuation"
version = 1
kind = "xlsx"
source = "example-valuer"
produces = ["valuations", "balances"]
description = "Example spreadsheet with one account total and a cash sheet"
status = "approved"

[detect]
filename_glob = "*.xlsx"
required_sheets = ["Summary", "Cash"]

[read]
date_format = "%d/%m/%Y"

[account]
sheet = "Summary"
label = "Account"

[valuations]
sheet = "Summary"
layout = "key_value"

[valuations.fields]
as_of       = { label = "End Date" }
total_value = { label = "Total Value" }
currency    = { label = "Currency" }
cost        = { label = "Net Deposits", optional = true }

[balances]
sheet = "Cash"
layout = "table"
header_contains = ["Date", "Balance"]
take = "last_row"

[balances.fields]
as_of    = { sheet = "Summary", label = "End Date" }
balance  = { column = "Balance" }
currency = { sheet = "Summary", label = "Currency" }

[period]
sheet = "Summary"
layout = "key_value"

[period.fields]
start = { label = "Start Date" }
end   = { label = "End Date" }
"""

VALUER_TOML = """\
[example-valuer]
name = "Example Valuer"
country = "US"
blueprints = ["example-sheet-valuation"]

[[example-valuer.accounts]]
alias = "Managed"
owner = "ann"
currency = "USD"
match = "042"
"""


def summary(**overrides: Any) -> list[list[Any]]:
    values: dict[str, Any] = {
        "Account": "FAKE-0042",
        "Currency": "USD",
        "Start Date": "01/12/2026",
        "End Date": "31/12/2026",
        "Total Value": 1000.5,
        "Net Deposits": 900,
    }
    values.update(overrides)
    return [[label, value] for label, value in values.items()]


CASH_ROWS: list[list[Any]] = [
    ["Date", "Balance"],
    ["01/12/2026", 150],
    ["31/12/2026", 200.25],
]


def workbook(path: Path, **overrides: Any) -> Path:
    return make_workbook(path, {"Summary": summary(**overrides), "Cash": CASH_ROWS})


@pytest.fixture
def valuation_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "home"
    blueprints = tmp_path / "blueprints"
    blueprints.mkdir()
    write(blueprints, "example-sheet-valuation@1.toml", VALUATION_TOML)
    for name in ("config", "inbox", "archive", "data"):
        (root / name).mkdir(parents=True)
    config = root / "config"
    (config / "famfin.toml").write_text(
        FAMFIN_TOML.replace("BDIR", blueprints.as_posix()), encoding="utf-8"
    )
    (config / "investments.toml").write_text(VALUER_TOML, encoding="utf-8")
    monkeypatch.setenv("FAMFIN_HOME", str(root))
    return root


@pytest.fixture
def valuation_blueprint(tmp_path: Path) -> Any:
    directory = tmp_path / "bps"
    directory.mkdir()
    write(directory, "example-sheet-valuation@1.toml", VALUATION_TOML)
    return BlueprintLoader([directory], include_builtin=False).newest("example-sheet-valuation")


def blueprint_errors(tmp_path: Path, toml: str) -> str:
    path = tmp_path / "x@1.toml"
    path.write_text(toml.replace("example-sheet-valuation", "x"), encoding="utf-8")
    loaded, errors = load_blueprint_file(path)
    assert loaded is None
    return "\n".join(errors)


# --- parsing ---------------------------------------------------------------------------------


def test_parse_valuation_balance_and_period_from_workbook(
    tmp_path: Path, valuation_blueprint: Any
) -> None:
    result = XlsxParser().parse(workbook(tmp_path / "in.xlsx"), valuation_blueprint)
    (valuation,) = result.valuations
    assert valuation.as_of == date(2026, 12, 31)
    assert valuation.total_value == Money(Decimal("1000.5"), "USD")
    assert valuation.cost == Money(Decimal(900), "USD")
    (balance,) = result.balances
    assert (balance.as_of, balance.balance.amount) == (date(2026, 12, 31), Decimal("200.25"))
    assert result.period == (date(2026, 12, 1), date(2026, 12, 31))


def test_parse_valuation_without_optional_cost_label_has_no_cost(
    tmp_path: Path, valuation_blueprint: Any
) -> None:
    rows = [r for r in summary() if r[0] != "Net Deposits"]
    path = make_workbook(tmp_path / "in.xlsx", {"Summary": rows, "Cash": CASH_ROWS})
    (valuation,) = XlsxParser().parse(path, valuation_blueprint).valuations
    assert valuation.cost is None


def test_parse_period_start_after_end_fails_naming_the_section_not_the_values(
    tmp_path: Path, valuation_blueprint: Any
) -> None:
    path = workbook(tmp_path / "in.xlsx", **{"Start Date": "02/01/2027"})
    with pytest.raises(ValueError, match=r"\[period\]: start is after end") as info:
        XlsxParser().parse(path, valuation_blueprint)
    assert "2027" not in str(info.value) and "2026" not in str(info.value)


def test_parse_period_equal_start_and_end_is_accepted(
    tmp_path: Path, valuation_blueprint: Any
) -> None:
    path = workbook(tmp_path / "in.xlsx", **{"Start Date": "31/12/2026"})
    assert XlsxParser().parse(path, valuation_blueprint).period == (
        date(2026, 12, 31),
        date(2026, 12, 31),
    )


def test_parse_period_bad_date_names_section_and_field_only(
    tmp_path: Path, valuation_blueprint: Any
) -> None:
    path = workbook(tmp_path / "in.xlsx", **{"Start Date": "ZZ-SECRET-77"})
    with pytest.raises(ValueError, match=r"\[period\]: field start") as info:
        XlsxParser().parse(path, valuation_blueprint)
    assert "ZZ-SECRET-77" not in str(info.value)


def test_blueprint_period_on_xml_kind_is_rejected(tmp_path: Path) -> None:
    toml = bp_samples.BROKER_TOML + (
        '\n[period]\nsheet = "S"\nlayout = "key_value"\n'
        '[period.fields]\nstart = { value = "2026-01-01" }\nend = { value = "2026-01-31" }\n'
    )
    path = tmp_path / "example-broker-xml@1.toml"
    path.write_text(toml, encoding="utf-8")
    loaded, errors = load_blueprint_file(path)
    assert loaded is None
    assert any("[period] section: only valid for kind xlsx, not xml" in e for e in errors)


def test_blueprint_period_on_delimited_kind_is_rejected(tmp_path: Path) -> None:
    toml = bp_samples.BANK_TOML + (
        '\n[period]\nsheet = "S"\nlayout = "key_value"\n'
        '[period.fields]\nstart = { value = "2026-01-01" }\nend = { value = "2026-01-31" }\n'
    )
    path = tmp_path / "example-bank-csv@1.toml"
    path.write_text(toml, encoding="utf-8")
    loaded, errors = load_blueprint_file(path)
    assert loaded is None
    assert any("only valid for kind xlsx, not delimited" in e for e in errors)


def test_blueprint_period_needs_both_fields_known_sheet_and_valid_sources(tmp_path: Path) -> None:
    broken = VALUATION_TOML.replace(
        'end   = { label = "End Date" }', 'finish = { column = "x" }'
    ).replace('[period]\nsheet = "Summary"', '[period]\nsheet = "Elsewhere"')
    errors = blueprint_errors(tmp_path, broken)
    assert "[period.fields] finish: not a period field" in errors
    assert "[period.fields] finish: column is not valid for a period" in errors
    assert "[period.fields] end: required field is not mapped" in errors
    assert "[period] sheet: 'Elsewhere' is not in [detect] required_sheets" in errors


def test_blueprint_valuations_requires_total_value_and_currency(tmp_path: Path) -> None:
    broken = VALUATION_TOML.replace('total_value = { label = "Total Value" }\n', "")
    assert "[valuations.fields] total_value: required field is not mapped" in blueprint_errors(
        tmp_path, broken
    )


def test_blueprint_valuations_unknown_field_is_rejected(tmp_path: Path) -> None:
    broken = VALUATION_TOML.replace(
        'cost        = { label = "Net Deposits", optional = true }',
        'quantity    = { label = "Net Deposits" }',
    )
    assert "not a canonical field of valuations" in blueprint_errors(tmp_path, broken)


# --- canonical JSON ----------------------------------------------------------------------------


def test_to_json_without_valuations_or_period_keeps_the_previous_keys(
    tmp_path: Path, bdir: Path, bank_bp: Path
) -> None:
    bank = BlueprintLoader([bdir]).newest("example-bank-csv")
    sample = write(tmp_path, "bank.csv", bp_samples.BANK_CSV, "latin-1")
    parsed = DelimitedParser().parse(sample, bank)
    assert list(json.loads(to_json(parsed))) == [
        "accounts",
        "transactions",
        "balances",
        "positions",
        "warnings",
    ]


def test_to_json_with_valuations_and_period_adds_both_after_the_older_keys(
    tmp_path: Path, valuation_blueprint: Any
) -> None:
    parsed = XlsxParser().parse(workbook(tmp_path / "in.xlsx"), valuation_blueprint)
    canonical = to_canonical(parsed)
    assert list(canonical) == [
        "accounts",
        "transactions",
        "balances",
        "positions",
        "valuations",
        "period",
        "warnings",
    ]
    assert canonical["valuations"] == [
        {
            "account": "acct-1",
            "as_of": "2026-12-31",
            "total_value": "1000.500000",
            "currency": "USD",
            "cost": "900",
        }
    ]
    assert canonical["period"] == {"start": "2026-12-01", "end": "2026-12-31"}


def test_to_json_valuation_without_cost_emits_null_cost(
    tmp_path: Path, valuation_blueprint: Any
) -> None:
    rows = [r for r in summary() if r[0] != "Net Deposits"]
    path = make_workbook(tmp_path / "in.xlsx", {"Summary": rows, "Cash": CASH_ROWS})
    canonical = to_canonical(XlsxParser().parse(path, valuation_blueprint))
    assert canonical["valuations"][0]["cost"] is None


# --- import --------------------------------------------------------------------------------


def test_import_workbook_stores_valuation_balance_and_period(
    valuation_home: Path,
) -> None:
    workbook(valuation_home / "inbox" / "statement.xlsx")
    code, out = run("import")
    assert code == 0, out
    assert "valuations=1" in out and "balances=1" in out
    assert "FAKE-0042" not in out
    assert (valuation_home / "archive" / "example-valuer" / "2026" / "statement.xlsx").is_file()
    ledger = SqliteLedgerRepository(valuation_home / "data" / "famfin.db")
    try:
        (valuation,) = ledger.get_valuations()
        assert valuation.account_id == "example-valuer-managed"
        assert valuation.total_value == Money(Decimal("1000.5"), "USD")
        assert valuation.cost == Money(Decimal(900), "USD")
        (balance,) = ledger.get_balances()
        assert balance.as_of == date(2026, 12, 31)
        (batch,) = ledger.list_batches()
        assert batch.period == (date(2026, 12, 1), date(2026, 12, 31))
        assert batch.counts["valuations"] == 1
    finally:
        ledger.close()


def test_batches_list_shows_the_export_period(valuation_home: Path) -> None:
    workbook(valuation_home / "inbox" / "statement.xlsx")
    assert run("import")[0] == 0
    code, out = run("batches", "list")
    assert code == 0, out
    assert "Period" in out and "2026-12-01" in out and "2026-12-31" in out


def test_batches_list_without_period_leaves_the_cell_empty(home: Path) -> None:
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    assert run("import")[0] == 0
    code, out = run("batches", "list")
    assert code == 0 and "Period" in out and " to " not in out


def test_import_same_workbook_again_is_already_imported(valuation_home: Path) -> None:
    first = workbook(valuation_home / "inbox" / "statement.xlsx")
    shutil.copy(first, valuation_home / "copy.xlsx")
    assert run("import")[0] == 0
    shutil.copy(valuation_home / "copy.xlsx", valuation_home / "inbox" / "again.xlsx")
    code, out = run("import")
    assert code == 0 and "already imported" in out


def test_import_newer_export_replaces_valuation_and_balance_of_the_same_day(
    valuation_home: Path,
) -> None:
    workbook(valuation_home / "inbox" / "first.xlsx")
    assert run("import")[0] == 0
    workbook(valuation_home / "inbox" / "second.xlsx", **{"Total Value": 1200})
    assert run("import")[0] == 0
    ledger = SqliteLedgerRepository(valuation_home / "data" / "famfin.db")
    try:
        (valuation,) = ledger.get_valuations()
        assert valuation.total_value.amount == Decimal(1200)
        assert len(ledger.list_batches()) == 2
    finally:
        ledger.close()


TABLE_VALUATION_TOML = VALUATION_TOML.replace(
    """[valuations]
sheet = "Summary"
layout = "key_value"

[valuations.fields]
as_of       = { label = "End Date" }
total_value = { label = "Total Value" }
currency    = { label = "Currency" }
cost        = { label = "Net Deposits", optional = true }""",
    """[valuations]
sheet = "Values"
layout = "table"
header_contains = ["Day", "Total"]

[valuations.fields]
as_of       = { column = "Day" }
total_value = { column = "Total" }
currency    = { label = "Currency", sheet = "Summary" }""",
).replace(
    'required_sheets = ["Summary", "Cash"]', 'required_sheets = ["Summary", "Cash", "Values"]'
)


def table_workbook(path: Path, days: list[str]) -> Path:
    values: list[list[Any]] = [["Day", "Total"], *[[day, 10 + i] for i, day in enumerate(days)]]
    return make_workbook(path, {"Summary": summary(), "Cash": CASH_ROWS, "Values": values})


def test_import_duplicate_valuation_dates_in_one_file_fail_the_file(
    valuation_home: Path,
) -> None:
    write(
        valuation_home.parent / "blueprints", "example-sheet-valuation@1.toml", TABLE_VALUATION_TOML
    )
    table_workbook(valuation_home / "inbox" / "dup.xlsx", ["31/12/2026", "31/12/2026"])
    code, out = run("import")
    assert code == 1
    assert "duplicate valuation rows as of 2026-12-31" in out
    assert (valuation_home / "inbox" / "dup.xlsx").is_file()
    assert "10" not in out.split("as of 2026-12-31")[1]  # no amounts in the reason


def test_import_valuation_dates_decide_the_archive_year(valuation_home: Path) -> None:
    write(
        valuation_home.parent / "blueprints", "example-sheet-valuation@1.toml", TABLE_VALUATION_TOML
    )
    table_workbook(valuation_home / "inbox" / "two.xlsx", ["30/12/2027", "31/12/2026"])
    code, out = run("import")
    assert code == 0, out
    assert (valuation_home / "archive" / "example-valuer" / "2027" / "two.xlsx").is_file()


# --- coverage ------------------------------------------------------------------------------


D1 = date(2026, 12, 30)
D2 = date(2026, 12, 31)


def balance(account: str, day: date) -> BalanceSnapshot:
    return BalanceSnapshot(account, day, Money(Decimal(1), "USD"), "b1")


def valuation(account: str, day: date) -> AccountValuation:
    return AccountValuation(account, day, Money(Decimal(5), "USD"), None, "b1")


def test_snapshot_coverage_valuations_without_balances_cover_balances_at_newest_date() -> None:
    covered = _snapshot_coverage(
        [], [], {"valuations", "balances"}, "b9", [valuation("a", D1), valuation("a", D2)]
    )
    assert covered == [
        SnapshotCoverage("a", SnapshotKind.BALANCES, D2, "b9"),
        SnapshotCoverage("a", SnapshotKind.VALUATIONS, D1, "b9"),
        SnapshotCoverage("a", SnapshotKind.VALUATIONS, D2, "b9"),
    ]


def test_snapshot_coverage_balances_without_valuation_rows_cover_an_empty_valuation_snapshot() -> (
    None
):
    covered = _snapshot_coverage([balance("a", D2)], [], {"valuations", "balances"}, "b9", [])
    assert covered == [
        SnapshotCoverage("a", SnapshotKind.BALANCES, D2, "b9"),
        SnapshotCoverage("a", SnapshotKind.VALUATIONS, D2, "b9"),
    ]


def test_snapshot_coverage_skips_valuations_the_blueprint_does_not_produce() -> None:
    covered = _snapshot_coverage([balance("a", D2)], [], {"balances"}, "b9", [valuation("a", D2)])
    assert covered == [SnapshotCoverage("a", SnapshotKind.BALANCES, D2, "b9")]


def test_statement_blueprint_without_period_section_parses_period_none(tmp_path: Path) -> None:
    from xlsx_helpers import load, statement

    parsed = XlsxParser().parse(
        statement(tmp_path / "in.xlsx"),
        load(tmp_path / "bps", "example-sheet-statement", STATEMENT_TOML),
    )
    assert parsed.period is None and parsed.valuations == []
