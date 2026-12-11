from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from ledger_helpers import batch

from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.app.report_models import AllocationBucket, HoldingKind, HoldingType
from famfin.app.reports import ReportService
from famfin.domain.model import (
    Account,
    AccountValuation,
    AssetClass,
    BalanceSnapshot,
    FxRate,
    Instrument,
    PositionSnapshot,
    SnapshotCoverage,
    SnapshotKind,
)
from famfin.domain.money import Money
from famfin.web.app import create_app

# Fictional data only. Base currency CHF; USD/CHF is 0.5 where a rate is stored.
TODAY = date(2025, 3, 31)
D1 = date(2025, 3, 28)
D2 = date(2025, 3, 31)
PORT = 8000
LOCAL = f"http://127.0.0.1:{PORT}"

ANN = Account("bank-main", "bank", "Main", "ann", "CHF", "bank")
MANAGED = Account("valuer-m", "valuer", "Managed", "ann", "CHF", "broker")
MANAGED_USD = Account("valuer-u", "valuer", "Managed USD", "ann", "USD", "broker")
JOINT = Account(
    "valuer-j", "valuer", "Joint Managed", "joint", "CHF", "broker", share=Decimal("0.5")
)
BOB_MANAGED = Account("valuer-b", "valuer", "Bob Managed", "bob", "CHF", "broker")
ACCOUNTS = [ANN, MANAGED, MANAGED_USD, JOINT, BOB_MANAGED]


class FixedClock:
    def today(self) -> date:
        return TODAY


def dec(text: str) -> Decimal:
    return Decimal(text)


def chf(text: str) -> Money:
    return Money(dec(text), "CHF")


def valuation(
    account: Account,
    day: date,
    total: str,
    cost: str | None = None,
    currency: str = "CHF",
    batch_id: str = "b1",
) -> AccountValuation:
    return AccountValuation(
        account.id,
        day,
        Money(dec(total), currency),
        None if cost is None else Money(dec(cost), currency),
        batch_id,
    )


def balance(
    account: Account, day: date, amount: str, currency: str = "CHF", batch_id: str = "b1"
) -> BalanceSnapshot:
    return BalanceSnapshot(account.id, day, Money(dec(amount), currency), batch_id)


def position(account: Account, day: date, value: str) -> PositionSnapshot:
    return PositionSnapshot(
        account_id=account.id,
        as_of=day,
        instrument=Instrument("AAA", None, AssetClass.STOCK, "CHF"),
        quantity=dec("10"),
        price=Money(dec(value) / 10, "CHF"),
        market_value=chf(value),
        cost_basis=None,
        batch_id="b1",
    )


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[SqliteLedgerRepository]:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    yield repo
    repo.close()


def save(
    ledger: SqliteLedgerRepository,
    *,
    valuations: list[AccountValuation] | None = None,
    balances: list[BalanceSnapshot] | None = None,
    positions: list[PositionSnapshot] | None = None,
    rates: list[FxRate] | None = None,
    coverage: list[SnapshotCoverage] | None = None,
    number: int = 1,
) -> None:
    ledger.save_batch(
        batch(number, sha=str(number) * 64),
        [],
        balances or [],
        positions or [],
        ACCOUNTS,
        rates=rates or [],
        coverage=coverage,
        valuations=valuations or [],
    )


def usd_rate() -> FxRate:
    return FxRate(D1, "USD", "CHF", dec("0.5"), "b1")


def service(ledger: SqliteLedgerRepository, accounts: list[Account] | None = None) -> ReportService:
    return ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock(), accounts)


# --- ledger ----------------------------------------------------------------------------------


def test_get_valuations_round_trips_exact_decimals_and_missing_cost(
    ledger: SqliteLedgerRepository,
) -> None:
    saved = [
        valuation(MANAGED, D1, "1000.123456789", cost="900.5"),
        valuation(MANAGED_USD, D1, "5", currency="USD"),
    ]
    save(ledger, valuations=saved)
    assert ledger.get_valuations() == saved
    assert ledger.get_valuations(account_id=MANAGED.id) == saved[:1]


def test_get_valuations_returns_latest_covered_date_on_or_before(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, date(2025, 3, 1), "10")])
    save(ledger, valuations=[valuation(MANAGED, D1, "20", batch_id="b2")], number=2)
    assert [v.total_value.amount for v in ledger.get_valuations()] == [dec("20")]
    assert [v.total_value.amount for v in ledger.get_valuations(as_of=date(2025, 3, 15))] == [
        dec("10")
    ]
    assert ledger.get_valuations(as_of=date(2025, 2, 1)) == []


def test_save_batch_newer_valuation_replaces_the_snapshot_of_the_same_day(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, D1, "10", cost="5")])
    save(ledger, valuations=[valuation(MANAGED, D1, "30", batch_id="b2")], number=2)
    (found,) = ledger.get_valuations()
    assert (found.total_value.amount, found.cost, found.batch_id) == (dec("30"), None, "b2")


def test_save_batch_empty_covered_valuations_snapshot_clears_the_old_rows(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, D1, "10")])
    cover = SnapshotCoverage(MANAGED.id, SnapshotKind.VALUATIONS, D1, "b2")
    save(ledger, coverage=[cover], number=2)
    assert ledger.get_valuations() == []
    assert [(c.kind, c.as_of) for c in ledger.get_coverage()] == [(SnapshotKind.VALUATIONS, D1)]


def test_save_batch_valuation_with_unknown_batch_rolls_everything_back(
    ledger: SqliteLedgerRepository,
) -> None:
    from famfin.ports import LedgerError

    with pytest.raises(LedgerError):
        save(ledger, valuations=[valuation(MANAGED, D1, "10", batch_id="missing")])
    assert ledger.list_batches() == [] and ledger.get_valuations() == []


def test_latest_import_per_account_counts_valuation_rows(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, D1, "10")])
    assert list(ledger.latest_import_per_account()) == [MANAGED.id]


def test_save_batch_stores_and_lists_the_period(ledger: SqliteLedgerRepository) -> None:
    from dataclasses import replace

    ledger.save_batch(replace(batch(1), period=(date(2025, 3, 1), D1)), [], [], [], [ANN], rates=[])
    ledger.save_batch(batch(2, sha="2" * 64), [], [], [], [ANN], rates=[])
    newest, oldest = ledger.list_batches()
    assert oldest.period == (date(2025, 3, 1), D1) and newest.period is None


def downgrade(db: Path, *, version: int) -> None:
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE valuations")
        conn.execute("ALTER TABLE batches DROP COLUMN period_start")
        conn.execute("ALTER TABLE batches DROP COLUMN period_end")
        if version == 1:
            conn.execute("DROP TABLE fx_rates")
            conn.execute("DROP TABLE snapshot_coverage")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()


@pytest.mark.parametrize("version", [1, 2])
def test_open_older_database_upgrades_to_three_and_keeps_all_data(
    tmp_path: Path, version: int
) -> None:
    db = tmp_path / "data" / "famfin.db"
    first = SqliteLedgerRepository(db)
    save(
        first,
        balances=[balance(ANN, D1, "5")],
        positions=[position(MANAGED, D2, "7")],
        rates=[] if version == 1 else [usd_rate()],
    )
    first.close()
    downgrade(db, version=version)
    upgraded = SqliteLedgerRepository(db)
    try:
        assert [b.balance.amount for b in upgraded.get_balances()] == [dec("5")]
        assert [p.market_value.amount for p in upgraded.get_positions()] == [dec("7")]
        assert [b.id for b in upgraded.list_batches()] == ["b1"]
        assert upgraded.list_batches()[0].period is None
        assert (upgraded.latest_rate("USD", "CHF", D2) is not None) == (version == 2)
        save(upgraded, valuations=[valuation(MANAGED, D2, "9", batch_id="b2")], number=2)
        assert [v.total_value.amount for v in upgraded.get_valuations()] == [dec("9")]
    finally:
        upgraded.close()
    SqliteLedgerRepository(db).close()  # reopening is idempotent
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


# --- net worth -------------------------------------------------------------------------------


def test_net_worth_valuation_with_balance_counts_total_once_and_splits_cash(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger, valuations=[valuation(MANAGED, D1, "1000")], balances=[balance(MANAGED, D1, "200")]
    )
    worth = service(ledger).net_worth()
    assert worth.total == chf("1000")
    assert worth.by_type == {HoldingType.INVESTMENTS: chf("800"), HoldingType.CASH: chf("200")}
    assert worth.by_owner == {"ann": chf("1000")}
    assert worth.by_currency == {"CHF": chf("1000")}
    assert worth.complete and worth.warnings == [] and worth.data_as_of == D1


def test_net_worth_valuation_without_balance_is_all_investments(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, D1, "1000")])
    worth = service(ledger).net_worth()
    assert worth.by_type == {HoldingType.INVESTMENTS: chf("1000"), HoldingType.CASH: chf("0")}


def test_net_worth_valuation_wins_over_positions_of_the_same_account(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "1000")],
        positions=[position(MANAGED, D2, "300")],
        balances=[balance(ANN, D1, "50")],
    )
    worth = service(ledger).net_worth()
    assert worth.total == chf("1050")
    assert worth.by_type[HoldingType.INVESTMENTS] == chf("1000")
    assert service(ledger).holdings().total == chf("1000")


def test_net_worth_account_without_valuation_still_counts_positions_and_balances(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, positions=[position(MANAGED, D1, "300")], balances=[balance(MANAGED, D1, "20")])
    assert service(ledger).net_worth().total == chf("320")


def test_net_worth_foreign_valuation_converts_total_and_cash_at_its_date(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED_USD, D1, "1000", currency="USD")],
        balances=[balance(MANAGED_USD, D1, "200", "USD")],
        rates=[usd_rate()],
    )
    worth = service(ledger).net_worth()
    # 1000 * 0.5 = 500 in total, of which 200 * 0.5 = 100 is cash
    assert worth.total == chf("500")
    assert worth.by_type == {HoldingType.INVESTMENTS: chf("400"), HoldingType.CASH: chf("100")}
    assert worth.by_currency == {"USD": chf("500")}


def test_net_worth_foreign_valuation_without_rate_is_excluded_and_incomplete(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED_USD, D1, "1000", currency="USD")],
        balances=[balance(ANN, D1, "10")],
    )
    worth = service(ledger).net_worth()
    assert worth.total == chf("10")
    assert not worth.complete
    assert worth.warnings == ["no FX rate USD/CHF on or before 2025-03-28; value not included"]


def test_net_worth_valuation_with_unconvertible_cash_is_excluded_not_treated_as_one(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "1000")],
        balances=[balance(MANAGED, D1, "200", "USD")],
    )
    worth = service(ledger).net_worth()
    assert worth.total == chf("0") and not worth.complete
    assert worth.warnings == ["no FX rate USD/CHF on or before 2025-03-28; value not included"]


def test_net_worth_joint_valuation_counts_the_member_share_of_total_and_cash(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(JOINT, D1, "1000")],
        balances=[balance(JOINT, D1, "200")],
    )
    assert service(ledger).net_worth(member="ann").total == chf("500")
    member = service(ledger).net_worth(member="bob")
    assert member.by_type == {HoldingType.INVESTMENTS: chf("400"), HoldingType.CASH: chf("100")}
    assert service(ledger).net_worth().total == chf("1000")


def test_net_worth_member_view_leaves_out_another_members_valuation(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(BOB_MANAGED, D1, "1000")])
    assert service(ledger).net_worth(member="ann").total == chf("0")
    assert service(ledger).net_worth(member="bob").total == chf("1000")


def test_net_worth_old_valuation_is_stale_and_unvalued_account_is_not_included(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, date(2025, 3, 1), "1000")])
    worth = service(ledger, ACCOUNTS).net_worth()
    assert worth.stale_accounts == ["Managed"]
    assert worth.data_as_of == date(2025, 3, 1)
    assert "Managed" not in worth.not_included and "Main" in worth.not_included


def test_net_worth_before_the_first_valuation_date_has_no_value(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, D1, "1000")])
    assert service(ledger).net_worth(date(2025, 3, 1)).total == chf("0")


def test_net_worth_empty_covered_valuation_snapshot_hands_the_account_back_to_its_positions(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger, valuations=[valuation(MANAGED, D1, "1000")], positions=[position(MANAGED, D2, "7")]
    )
    cover = SnapshotCoverage(MANAGED.id, SnapshotKind.VALUATIONS, D2, "b2")
    save(ledger, coverage=[cover], number=2)
    assert service(ledger).net_worth().total == chf("7")


def test_net_worth_series_has_a_point_on_each_valuation_date(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, date(2025, 3, 1), "100")])
    save(ledger, valuations=[valuation(MANAGED, D1, "150", batch_id="b2")], number=2)
    points = service(ledger).net_worth_series()
    assert [(p.as_of, p.total) for p in points] == [
        (date(2025, 3, 1), chf("100")),
        (D1, chf("150")),
    ]


def test_net_worth_cash_split_converts_the_older_balance_at_the_valuation_date_rate(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED_USD, D2, "1000", currency="USD")],
        balances=[balance(MANAGED_USD, D1, "200", "USD")],
        rates=[usd_rate(), FxRate(D2, "USD", "CHF", dec("0.4"), "b1")],
    )
    worth = service(ledger).net_worth()
    # total 1000 * 0.4 = 400; cash 200 at the valuation date's 0.4 = 80, not 200 * 0.5
    assert worth.total == chf("400")
    assert worth.by_type == {HoldingType.INVESTMENTS: chf("320"), HoldingType.CASH: chf("80")}
    (row,) = service(ledger).holdings().rows
    assert row.value.base == chf("320")


def test_net_worth_cash_split_ignores_a_balance_newer_than_the_valuation(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "1000")],
        balances=[balance(MANAGED, date(2025, 3, 20), "50")],
    )
    save(ledger, balances=[balance(MANAGED, D2, "200", batch_id="b2")], number=2)
    worth = service(ledger).net_worth()
    assert worth.total == chf("1000")
    assert worth.by_type == {HoldingType.INVESTMENTS: chf("950"), HoldingType.CASH: chf("50")}
    cash = service(ledger).cash()
    assert [(r.account_alias, r.balance.base) for r in cash.rows] == [("Managed", chf("200"))]


def test_net_worth_valued_account_with_old_positions_is_not_stale(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, positions=[position(MANAGED, date(2025, 3, 1), "7")])
    save(ledger, valuations=[valuation(MANAGED, D2, "1000", batch_id="b2")], number=2)
    worth = service(ledger).net_worth()
    assert worth.stale_accounts == [] and worth.data_as_of == D2
    assert service(ledger).holdings().stale_accounts == []


def test_net_worth_newer_positions_of_a_valued_account_do_not_set_data_as_of(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "1000")],
        positions=[position(MANAGED, D2, "7")],
    )
    assert service(ledger).net_worth().data_as_of == D1


def test_stale_and_data_as_of_ignore_an_empty_valuation_snapshot_when_positions_are_used(
    ledger: SqliteLedgerRepository,
) -> None:
    old = date(2025, 2, 1)
    save(ledger, valuations=[valuation(MANAGED, old, "1000")])
    cover = SnapshotCoverage(MANAGED.id, SnapshotKind.VALUATIONS, old, "b2")
    save(ledger, coverage=[cover], positions=[position(MANAGED, D2, "7")], number=2)
    worth = service(ledger).net_worth()
    assert worth.total == chf("7")
    assert worth.stale_accounts == [] and worth.data_as_of == D2
    holdings = service(ledger).holdings()
    assert holdings.stale_accounts == [] and holdings.data_as_of == D2


# --- investments view ------------------------------------------------------------------------


def test_holdings_valuation_row_subtracts_cash_from_value_and_cost(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "1000", cost="900")],
        balances=[balance(MANAGED, D1, "200")],
    )
    holdings = service(ledger).holdings()
    (row,) = holdings.rows
    assert row.kind is HoldingKind.VALUATION
    assert (row.quantity, row.price, row.asset_class, row.symbol) == (None, None, None, "")
    assert row.value.base == chf("800")
    assert row.cost is not None and row.cost.base == chf("700")
    assert row.gain == chf("100")
    assert row.gain_pct == dec("100") / dec("700")
    assert row.share == dec("1")
    assert holdings.total == chf("800")
    assert holdings.by_asset_class == {AllocationBucket.ACCOUNT_VALUATION: chf("800")}
    assert holdings.by_currency == {"CHF": chf("800")}
    assert holdings.data_as_of == D1 and holdings.complete


def test_holdings_valuation_without_cost_has_no_cost_gain_or_percentage(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger, valuations=[valuation(MANAGED, D1, "1000")], balances=[balance(MANAGED, D1, "200")]
    )
    (row,) = service(ledger).holdings().rows
    assert row.cost is None and row.gain is None and row.gain_pct is None
    assert row.value.base == chf("800")


def test_holdings_valuation_with_cost_not_above_cash_has_no_percentage(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "1000", cost="200")],
        balances=[balance(MANAGED, D1, "200")],
    )
    (row,) = service(ledger).holdings().rows
    assert row.gain == chf("800") and row.gain_pct is None


def test_holdings_foreign_valuation_converts_value_cost_and_gain(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED_USD, D1, "1000", cost="900", currency="USD")],
        balances=[balance(MANAGED_USD, D1, "200", "USD")],
        rates=[usd_rate()],
    )
    holdings = service(ledger).holdings()
    (row,) = holdings.rows
    # total 500, cash 100, cost 450 -> invested 400, invested cost 350
    assert row.value.base == chf("400") and row.value.rate == dec("0.5")
    assert row.cost is not None and row.cost.base == chf("350")
    assert row.gain == chf("50")
    assert holdings.by_currency == {"USD": chf("400")}


def test_holdings_foreign_valuation_without_rate_shows_no_value_and_is_incomplete(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED_USD, D1, "1000", cost="900", currency="USD")])
    holdings = service(ledger).holdings()
    (row,) = holdings.rows
    assert row.value.base is None and row.gain is None and row.share is None
    assert holdings.total == chf("0") and not holdings.complete
    assert holdings.by_asset_class == {}


def test_holdings_valuation_row_shares_the_portfolio_with_positions(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "300")],
        positions=[position(ANN, D1, "100")],
    )
    holdings = service(ledger).holdings()
    shares = {row.account_alias: row.share for row in holdings.rows}
    assert shares == {"Managed": dec("0.75"), "Main": dec("0.25")}
    assert holdings.by_asset_class == {
        AllocationBucket.ACCOUNT_VALUATION: chf("300"),
        AssetClass.STOCK: chf("100"),
    }


def test_holdings_joint_valuation_row_scales_and_reports_the_share(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger,
        valuations=[valuation(JOINT, D1, "1000", cost="900")],
        balances=[balance(JOINT, D1, "200")],
    )
    (row,) = service(ledger).holdings(member="ann").rows
    # half of 1000 total, 200 cash and 900 cost
    assert row.value.base == chf("400") and row.account_share == dec("0.5")
    assert row.cost is not None and row.cost.base == chf("350")
    assert row.gain == chf("50")
    assert service(ledger).holdings().rows[0].account_share is None


def test_holdings_positions_of_a_valued_account_are_not_listed(
    ledger: SqliteLedgerRepository,
) -> None:
    save(ledger, valuations=[valuation(MANAGED, D1, "300")], positions=[position(MANAGED, D1, "5")])
    holdings = service(ledger).holdings()
    assert [r.kind for r in holdings.rows] == [HoldingKind.VALUATION]


def test_cash_view_still_lists_the_balance_of_a_valued_account(
    ledger: SqliteLedgerRepository,
) -> None:
    save(
        ledger, valuations=[valuation(MANAGED, D1, "1000")], balances=[balance(MANAGED, D1, "200")]
    )
    cash = service(ledger).cash()
    assert [(r.account_alias, r.balance.base) for r in cash.rows] == [("Managed", chf("200"))]
    assert cash.total == chf("200")


# --- web -------------------------------------------------------------------------------------


@pytest.fixture
def client(ledger: SqliteLedgerRepository) -> Iterator[TestClient]:
    save(
        ledger,
        valuations=[valuation(MANAGED, D1, "1000", cost="900")],
        balances=[balance(MANAGED, D1, "200")],
        positions=[position(ANN, D1, "100")],
    )
    app = create_app(service(ledger, ACCOUNTS), FixedClock(), "CHF", port=PORT)
    with TestClient(app, base_url=LOCAL) as test_client:
        yield test_client


def test_investments_page_valuation_row_shows_account_value_and_dashes(
    client: TestClient,
) -> None:
    page = client.get("/investments").text
    assert "Managed" in page and "account value" in page and "account valuation" in page
    row = next(r for r in page.split("<tr>") if "Managed" in r and "account value" in r)
    assert "800.00" in row and "700.00" in row and "100.00" in row
    assert row.count("&#8212;") + row.count("—") >= 2  # quantity and price are dashes
    assert "Allocation by asset class" in page


def test_net_worth_page_counts_the_valuation_once(client: TestClient) -> None:
    page = client.get("/").text
    assert "1,100.00 CHF" in page  # 1000 valuation (cash 200 inside) + 100 position
