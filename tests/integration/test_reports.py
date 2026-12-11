from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from ledger_helpers import ACCOUNT, batch, txn

from famfin.adapters.clock import SystemClock
from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.app.import_service import _snapshot_coverage
from famfin.app.report_models import STALE_AFTER_DAYS, HoldingType
from famfin.app.reports import UNKNOWN_OWNER, ReportService
from famfin.domain.model import (
    Account,
    AssetClass,
    BalanceSnapshot,
    FxRate,
    Instrument,
    PositionSnapshot,
    SnapshotCoverage,
    SnapshotKind,
)
from famfin.domain.money import Money

# Fictional data only. Base currency CHF; EUR and USD are foreign.
TODAY = date(2025, 3, 31)
D1 = date(2025, 3, 28)
D2 = date(2025, 3, 31)
OLD = date(2025, 2, 1)

ANN = Account("bank-main", "bank", "Main", "ann", "CHF", "bank")
BOB = Account("broker-b", "broker", "Broker B", "bob", "USD", "broker")
CARD = Account("card-c", "card", "Card", "ann", "CHF", "card")


class FixedClock:
    def today(self) -> date:
        return TODAY


def dec(text: str) -> Decimal:
    return Decimal(text)


def chf(text: str) -> Money:
    return Money(dec(text), "CHF")


def position(
    account: Account,
    day: date,
    symbol: str,
    value: str,
    currency: str = "USD",
    cost: str | None = None,
    asset_class: AssetClass = AssetClass.STOCK,
) -> PositionSnapshot:
    return PositionSnapshot(
        account_id=account.id,
        as_of=day,
        instrument=Instrument(symbol, None, asset_class, currency),
        quantity=dec("10"),
        price=Money(dec(value) / 10, currency),
        market_value=Money(dec(value), currency),
        cost_basis=None if cost is None else Money(dec(cost), currency),
        batch_id="b1",
    )


def balance(account: Account, day: date, amount: str, currency: str) -> BalanceSnapshot:
    return BalanceSnapshot(account.id, day, Money(dec(amount), currency), "b1")


def rate(day: date, source: str, target: str, value: str) -> FxRate:
    return FxRate(day, source, target, dec(value), "b1")


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[SqliteLedgerRepository]:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    yield repo
    repo.close()


def service(ledger: SqliteLedgerRepository, accounts: list[Account] | None = None) -> ReportService:
    return ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock(), accounts)


def save(
    ledger: SqliteLedgerRepository,
    *,
    balances: list[BalanceSnapshot] | None = None,
    positions: list[PositionSnapshot] | None = None,
    rates: list[FxRate] | None = None,
    batch_number: int = 1,
) -> None:
    ledger.save_batch(
        batch(batch_number, sha=str(batch_number) * 64),
        [],
        balances or [],
        positions or [],
        [ANN, BOB, CARD],
        rates=rates or [],
    )


def seed_standard(ledger: SqliteLedgerRepository) -> None:
    # EUR/CHF direct 0.5; USD/CHF only as CHF->USD 4, so the inverse is 0.25.
    save(
        ledger,
        balances=[
            balance(ANN, D1, "100", "CHF"),
            balance(ANN, D1, "40", "EUR"),
            balance(BOB, D2, "8", "USD"),
        ],
        positions=[
            position(BOB, D2, "AAA", "400", cost="300"),
            position(BOB, D2, "BBB", "200", asset_class=AssetClass.FUND),
        ],
        rates=[rate(D1, "EUR", "CHF", "0.5"), rate(D1, "CHF", "USD", "4")],
    )


def test_net_worth_mixed_currencies_sums_in_base(ledger: SqliteLedgerRepository) -> None:
    seed_standard(ledger)
    worth = service(ledger).net_worth()
    # cash: 100 + 40*0.5 + 8*0.25 = 122; investments: (400+200)*0.25 = 150
    assert worth.total == chf("272")
    assert worth.by_type == {HoldingType.INVESTMENTS: chf("150"), HoldingType.CASH: chf("122")}
    assert worth.by_owner == {"ann": chf("120"), "bob": chf("152")}
    assert worth.by_currency == {"CHF": chf("100"), "EUR": chf("20"), "USD": chf("152")}
    assert worth.complete and worth.warnings == []
    assert worth.data_as_of == D2
    assert worth.stale_accounts == []


def test_net_worth_missing_rate_excludes_amount_and_marks_incomplete(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[balance(ANN, D1, "100", "CHF"), balance(ANN, D1, "40", "EUR")],
    )
    worth = service(ledger).net_worth()
    assert worth.total == chf("100")
    assert not worth.complete
    assert worth.warnings == ["no FX rate EUR/CHF on or before 2025-03-28; value not included"]
    assert "EUR" not in worth.by_currency


def test_net_worth_old_rate_still_converts_with_warning(ledger: SqliteLedgerRepository) -> None:
    save(
        ledger,
        balances=[balance(ANN, D1, "40", "EUR")],
        rates=[rate(OLD, "EUR", "CHF", "0.5")],
    )
    worth = service(ledger).net_worth()
    assert (D1 - OLD).days > STALE_AFTER_DAYS
    assert worth.total == chf("20")
    assert worth.complete
    assert worth.warnings == ["FX rate EUR/CHF is from 2025-02-01, old for 2025-03-28"]


def test_net_worth_rate_exactly_at_threshold_has_no_warning(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[balance(ANN, D1, "40", "EUR")],
        rates=[rate(date(2025, 3, 21), "EUR", "CHF", "0.5")],
    )
    assert service(ledger).net_worth().warnings == []


def test_net_worth_stale_account_keeps_value_and_is_flagged(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[balance(ANN, date(2025, 3, 1), "100", "CHF"), balance(BOB, D2, "5", "CHF")],
    )
    worth = service(ledger).net_worth()
    assert worth.total == chf("105")
    assert worth.stale_accounts == ["Main"]
    assert worth.data_as_of == D2


def test_net_worth_account_without_snapshot_is_not_included(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, balances=[balance(ANN, D1, "100", "CHF")])
    worth = service(ledger, [ANN, BOB, CARD]).net_worth()
    assert worth.not_included == ["Broker B", "Card"]


def test_net_worth_without_configured_accounts_lists_none(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, balances=[balance(ANN, D1, "100", "CHF")])
    assert service(ledger).net_worth().not_included == []


def test_net_worth_latest_snapshot_per_record_type_on_or_before_date(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[balance(ANN, date(2025, 3, 20), "10", "CHF"), balance(ANN, D1, "30", "CHF")],
        positions=[position(ANN, date(2025, 3, 25), "AAA", "7", currency="CHF")],
    )
    on_26th = service(ledger).net_worth(date(2025, 3, 26))
    assert on_26th.by_type == {HoldingType.INVESTMENTS: chf("7"), HoldingType.CASH: chf("10")}
    assert service(ledger).net_worth(D2).total == chf("37")


def test_net_worth_empty_ledger_is_zero_and_complete(ledger: SqliteLedgerRepository) -> None:
    worth = service(ledger).net_worth()
    assert worth.total == chf("0")
    assert worth.complete and worth.data_as_of is None and worth.by_owner == {}


def test_net_worth_series_one_point_per_date_with_latest_values(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[balance(ANN, date(2025, 3, 1), "10", "CHF"), balance(ANN, D1, "30", "CHF")],
        positions=[position(ANN, date(2025, 3, 15), "AAA", "5", currency="CHF")],
    )
    points = service(ledger).net_worth_series(None, None)
    assert [(p.as_of, p.total) for p in points] == [
        (date(2025, 3, 1), chf("10")),
        (date(2025, 3, 15), chf("15")),
        (D1, chf("35")),
    ]
    assert all(p.complete for p in points)


def test_net_worth_series_start_and_end_filter_dates_not_history(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[balance(ANN, date(2025, 3, 1), "10", "CHF"), balance(ANN, D1, "30", "CHF")],
        positions=[position(ANN, date(2025, 3, 15), "AAA", "5", currency="CHF")],
    )
    points = service(ledger).net_worth_series(date(2025, 3, 10), date(2025, 3, 15))
    # the earlier balance still counts toward the first shown point
    assert [(p.as_of, p.total) for p in points] == [(date(2025, 3, 15), chf("15"))]


def test_net_worth_series_missing_rate_marks_point_incomplete(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, balances=[balance(ANN, D1, "10", "EUR")])
    points = service(ledger).net_worth_series(None, None)
    assert [(p.total, p.complete) for p in points] == [(chf("0"), False)]


def test_net_worth_series_empty_ledger_returns_no_points(ledger: SqliteLedgerRepository) -> None:
    assert service(ledger).net_worth_series(None, None) == []


def test_holdings_rows_gain_share_and_allocation(ledger: SqliteLedgerRepository) -> None:
    seed_standard(ledger)
    holdings = service(ledger).holdings()
    first, second = holdings.rows
    assert (first.symbol, first.account_alias, first.owner) == ("AAA", "Broker B", "bob")
    assert first.value.base == chf("100") and first.value.rate == dec("0.25")
    assert first.value.rate_as_of == D1
    assert first.cost is not None and first.cost.base == chf("75")
    assert first.gain == chf("25")
    assert first.gain_pct == dec("100") / dec("300")
    assert first.share == dec("100") / dec("150")
    assert second.cost is None and second.gain is None and second.gain_pct is None
    assert holdings.total == chf("150")
    assert holdings.by_asset_class == {AssetClass.STOCK: chf("100"), AssetClass.FUND: chf("50")}
    assert holdings.by_currency == {"USD": chf("150")}
    assert holdings.complete and holdings.data_as_of == D2


def test_holdings_missing_rate_leaves_base_empty_and_incomplete(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, positions=[position(BOB, D2, "AAA", "400", cost="300")])
    holdings = service(ledger).holdings()
    row = holdings.rows[0]
    assert row.value.base is None and row.gain is None and row.share is None
    # same-currency gain percentage does not need a rate
    assert row.gain_pct == dec("100") / dec("300")
    assert holdings.total == chf("0") and not holdings.complete
    assert holdings.warnings == ["no FX rate USD/CHF on or before 2025-03-31; value not included"]


def test_holdings_zero_cost_gain_pct_is_none(ledger: SqliteLedgerRepository) -> None:
    save(ledger, positions=[position(ANN, D2, "AAA", "5", currency="CHF", cost="0")])
    row = service(ledger).holdings().rows[0]
    assert row.gain == chf("5") and row.gain_pct is None


def test_holdings_empty_ledger_has_no_rows(ledger: SqliteLedgerRepository) -> None:
    holdings = service(ledger).holdings()
    assert holdings.rows == [] and holdings.total == chf("0") and holdings.data_as_of is None


def test_cash_rows_carry_last_import_and_converted_balances(
    ledger: SqliteLedgerRepository,
) -> None:
    seed_standard(ledger)
    rewritten = replace(balance(BOB, D2, "8", "USD"), batch_id="b3")
    save(ledger, balances=[rewritten], batch_number=3)
    view = service(ledger).cash()
    by_alias = {(r.account_alias, r.currency): r for r in view.rows}
    eur = by_alias[("Main", "EUR")]
    assert eur.balance.base == chf("20") and eur.owner == "ann" and eur.as_of == D1
    assert eur.last_import == datetime(2025, 2, 1, 12, tzinfo=UTC)
    assert by_alias[("Broker B", "USD")].last_import == datetime(2025, 2, 3, 12, tzinfo=UTC)
    assert view.total == chf("122") and view.complete


def test_cash_missing_rate_warns_and_flags_stale(ledger: SqliteLedgerRepository) -> None:
    save(ledger, balances=[balance(ANN, date(2025, 3, 1), "9", "EUR")])
    view = service(ledger).cash()
    assert view.rows[0].balance.base is None
    assert not view.complete and view.stale_accounts == ["Main"]
    assert len(view.warnings) == 1


def test_cash_empty_ledger_has_no_rows(ledger: SqliteLedgerRepository) -> None:
    view = service(ledger).cash()
    assert view.rows == [] and view.total == chf("0") and view.data_as_of is None


def test_snapshot_dates_are_distinct_ascending_and_filtered(
    ledger: SqliteLedgerRepository,
) -> None:
    seed_standard(ledger)
    assert ledger.snapshot_dates() == [D1, D2]
    assert ledger.snapshot_dates(start=D2) == [D2]
    assert ledger.snapshot_dates(end=D1) == [D1]
    assert ledger.snapshot_dates(start=date(2025, 4, 1)) == []


def test_get_balances_returns_latest_snapshot_per_account_on_or_before(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[balance(ANN, date(2025, 3, 1), "1", "CHF"), balance(ANN, D1, "2", "CHF")],
    )
    assert [b.balance.amount for b in ledger.get_balances()] == [dec("2")]
    assert [b.balance.amount for b in ledger.get_balances(as_of=date(2025, 3, 10))] == [dec("1")]
    assert ledger.get_balances(as_of=date(2025, 2, 1)) == []
    assert ledger.get_balances(account_id="nope") == []


def test_latest_import_per_account_empty_ledger_is_empty(ledger: SqliteLedgerRepository) -> None:
    assert ledger.latest_import_per_account() == {}


def cover(account: Account, kind: SnapshotKind, day: date, batch_id: str) -> SnapshotCoverage:
    return SnapshotCoverage(account.id, kind, day, batch_id)


def test_net_worth_sold_out_account_counts_only_cash_and_is_not_stale(
    ledger: SqliteLedgerRepository,
) -> None:
    jan = date(2025, 1, 31)
    save(ledger, positions=[position(BOB, jan, "AAA", "10000", currency="CHF")])
    cash = replace(balance(BOB, D2, "10000", "CHF"), batch_id="b2")
    ledger.save_batch(
        batch(2, sha="2" * 64),
        [],
        [cash],
        [],
        [BOB],
        rates=[],
        coverage=[
            cover(BOB, SnapshotKind.BALANCES, D2, "b2"),
            cover(BOB, SnapshotKind.POSITIONS, D2, "b2"),
        ],
    )
    worth = service(ledger).net_worth()
    assert worth.total == chf("10000")
    assert worth.by_type[HoldingType.INVESTMENTS] == chf("0")
    assert worth.stale_accounts == []
    assert service(ledger).holdings().rows == []
    assert service(ledger).net_worth(date(2025, 2, 15)).total == chf("10000")


def test_net_worth_series_includes_date_where_account_was_sold_out(
    ledger: SqliteLedgerRepository,
) -> None:
    jan = date(2025, 1, 31)
    save(ledger, positions=[position(BOB, jan, "AAA", "50", currency="CHF")])
    ledger.save_batch(
        batch(2, sha="2" * 64),
        [],
        [],
        [],
        [BOB],
        rates=[],
        coverage=[cover(BOB, SnapshotKind.POSITIONS, D2, "b2")],
    )
    points = service(ledger).net_worth_series(None, None)
    assert [(p.as_of, p.total) for p in points] == [(jan, chf("50")), (D2, chf("0"))]


def test_save_batch_empty_covered_snapshot_replaces_rows_of_same_date(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, positions=[position(BOB, D2, "AAA", "50", currency="CHF")])
    assert len(ledger.get_positions()) == 1
    ledger.save_batch(
        batch(2, sha="2" * 64),
        [],
        [],
        [],
        [BOB],
        rates=[],
        coverage=[cover(BOB, SnapshotKind.POSITIONS, D2, "b2")],
    )
    assert ledger.get_positions() == []


def test_snapshot_coverage_balances_only_file_covers_empty_positions_at_newest_date() -> None:
    covered = _snapshot_coverage(
        [balance(BOB, D1, "1", "CHF"), balance(BOB, D2, "1", "CHF")],
        [],
        {"balances", "positions"},
        "b9",
        [],
    )
    assert covered == [
        cover(BOB, SnapshotKind.POSITIONS, D2, "b9"),
        cover(BOB, SnapshotKind.BALANCES, D1, "b9"),
        cover(BOB, SnapshotKind.BALANCES, D2, "b9"),
    ]


def test_snapshot_coverage_skips_kinds_the_blueprint_does_not_produce() -> None:
    covered = _snapshot_coverage([balance(BOB, D1, "1", "CHF")], [], {"balances"}, "b9", [])
    assert covered == [cover(BOB, SnapshotKind.BALANCES, D1, "b9")]


def test_snapshot_coverage_file_without_snapshot_records_covers_nothing() -> None:
    assert _snapshot_coverage([], [], {"balances", "positions"}, "b9", []) == []


def downgrade(db: Path, *, version: int) -> None:
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE snapshot_coverage")
        if version == 1:
            conn.execute("DROP TABLE fx_rates")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()


@pytest.mark.parametrize("version", [1, 2])
def test_open_database_without_coverage_backfills_it_from_snapshot_rows(
    tmp_path: Path, version: int
) -> None:
    db = tmp_path / "data" / "famfin.db"
    first = SqliteLedgerRepository(db)
    save(
        first,
        balances=[balance(ANN, D1, "5", "CHF")],
        positions=[position(BOB, D2, "AAA", "7", currency="CHF")],
    )
    first.close()
    downgrade(db, version=version)
    upgraded = SqliteLedgerRepository(db)
    try:
        found = {(c.account_id, c.kind, c.as_of) for c in upgraded.get_coverage()}
        assert found == {
            (ANN.id, SnapshotKind.BALANCES, D1),
            (BOB.id, SnapshotKind.POSITIONS, D2),
        }
        assert [p.symbol for p in [x.instrument for x in upgraded.get_positions()]] == ["AAA"]
    finally:
        upgraded.close()
    SqliteLedgerRepository(db).close()  # reopening is idempotent
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


def test_cash_last_import_ignores_reimport_whose_rows_were_all_skipped(
    ledger: SqliteLedgerRepository,
) -> None:
    ledger.save_batch(batch(1, sha="1" * 64), [txn("f1", "b1")], [], [], [ACCOUNT], rates=[])
    ledger.save_batch(batch(2, sha="2" * 64), [txn("f1", "b2")], [], [], [ACCOUNT], rates=[])
    assert ledger.latest_import_per_account() == {"demo-main": datetime(2025, 2, 1, 12, tzinfo=UTC)}


def test_net_worth_account_first_snapshot_after_date_is_not_included(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, balances=[balance(ANN, D2, "100", "CHF")])
    before = service(ledger, [ANN]).net_worth(D1)
    assert before.not_included == ["Main"] and before.data_as_of is None
    assert service(ledger, [ANN]).net_worth(D2).not_included == []


def test_holdings_cost_without_rate_stays_complete_with_warning_and_no_gain(
    ledger: SqliteLedgerRepository,
) -> None:
    held = replace(
        position(ANN, D2, "AAA", "50", currency="CHF"),
        cost_basis=Money(dec("40"), "EUR"),
    )
    save(ledger, positions=[held])
    holdings = service(ledger).holdings()
    row = holdings.rows[0]
    assert holdings.complete and holdings.total == chf("50")
    assert row.gain is None and row.gain_pct is None
    assert row.cost is not None and row.cost.base is None
    assert holdings.warnings == ["no FX rate EUR/CHF on or before 2025-03-31; value not included"]


class _NoAccountsLedger:
    def __init__(self, inner: SqliteLedgerRepository) -> None:
        self._inner = inner

    def accounts(self) -> list[Account]:
        return []

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


def test_net_worth_unknown_account_owner_is_bucketed_under_unknown_label(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, balances=[balance(ANN, D2, "100", "CHF")])
    blind = ReportService(_NoAccountsLedger(ledger), LedgerFxRates(ledger), "CHF", FixedClock())  # type: ignore[arg-type]
    assert blind.net_worth().by_owner == {UNKNOWN_OWNER: chf("100")}
    assert blind.cash().rows[0].owner == UNKNOWN_OWNER


def test_system_clock_today_returns_a_date() -> None:
    assert isinstance(SystemClock().today(), date)


def test_net_worth_historical_date_measures_staleness_against_that_date(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        balances=[
            balance(ANN, date(2025, 2, 10), "1", "CHF"),
            balance(BOB, date(2025, 2, 1), "1", "CHF"),
        ],
    )
    worth = service(ledger).net_worth(date(2025, 2, 10))
    assert worth.stale_accounts == ["Broker B"]
    assert service(ledger).net_worth(date(2025, 2, 8)).stale_accounts == []
    assert service(ledger).cash(date(2025, 2, 10)).stale_accounts == ["Broker B"]


def test_save_batch_explicit_empty_coverage_still_replaces_and_exposes_rows(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, balances=[balance(ANN, D1, "1", "CHF")])
    newer = replace(balance(ANN, D1, "2", "CHF"), batch_id="b2")
    ledger.save_batch(batch(2, sha="2" * 64), [], [newer], [], [ANN], rates=[], coverage=[])
    assert [b.balance.amount for b in ledger.get_balances()] == [dec("2")]
