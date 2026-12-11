from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from ledger_helpers import batch

from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.app.reports import ReportService
from famfin.config.loader import ConfigError, FamfinConfig
from famfin.domain.model import (
    Account,
    AssetClass,
    BalanceSnapshot,
    FxRate,
    Instrument,
    PositionSnapshot,
)
from famfin.domain.money import Money
from famfin.web.app import create_app

# Fictional data. Base CHF, 1 USD = 2 CHF. Two members, one joint bank at the default share and
# one joint broker at an explicit 0.25.
FIRST = date(2025, 3, 1)
LATEST = date(2025, 3, 28)
TODAY = date(2025, 3, 31)
PORT = 8000
LOCAL = f"http://127.0.0.1:{PORT}"

ANN_BANK = Account("bank-ann", "bank", "Ann Bank", "ann", "CHF", "bank")
BOB_BANK = Account("bank-bob", "bank", "Bob Bank", "bob", "CHF", "bank")
ANN_BROKER = Account("broker-ann", "broker", "Ann Broker", "ann", "USD", "brokerage")
JOINT_BANK = Account(
    "bank-joint", "bank", "Joint Bank", "joint", "CHF", "bank", share=Decimal("0.5")
)
JOINT_BROKER = Account(
    "broker-joint", "broker", "Joint Broker", "joint", "USD", "brokerage", share=Decimal("0.25")
)
ACCOUNTS = [ANN_BANK, BOB_BANK, ANN_BROKER, JOINT_BANK, JOINT_BROKER]
MEMBERS = ("ann", "bob")


class FixedClock:
    def today(self) -> date:
        return TODAY


def money(text: str, currency: str) -> Money:
    return Money(Decimal(text), currency)


def balance(account: Account, day: date, amount: str, currency: str) -> BalanceSnapshot:
    return BalanceSnapshot(account.id, day, money(amount, currency), "b1")


def position(
    account: Account, symbol: str, value: str, cost: str, asset_class: AssetClass
) -> PositionSnapshot:
    return PositionSnapshot(
        account_id=account.id,
        as_of=LATEST,
        instrument=Instrument(symbol, None, asset_class, "USD"),
        quantity=Decimal("10"),
        price=money(str(Decimal(value) / 10), "USD"),
        market_value=money(value, "USD"),
        cost_basis=money(cost, "USD"),
        batch_id="b1",
    )


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[SqliteLedgerRepository]:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    repo.save_batch(
        batch(1, sha="1" * 64),
        [],
        [balance(ANN_BANK, FIRST, "500", "CHF"), balance(JOINT_BANK, FIRST, "100", "CHF")],
        [],
        ACCOUNTS,
        rates=[],
    )
    repo.save_batch(
        batch(2, sha="2" * 64),
        [],
        [
            balance(ANN_BANK, LATEST, "1000", "CHF"),
            balance(BOB_BANK, LATEST, "600", "CHF"),
            balance(JOINT_BANK, LATEST, "400", "CHF"),
            balance(JOINT_BROKER, LATEST, "80", "USD"),
        ],
        [
            position(ANN_BROKER, "AAA", "400", "300", AssetClass.STOCK),
            position(JOINT_BROKER, "BBB", "200", "100", AssetClass.FUND),
        ],
        ACCOUNTS,
        rates=[FxRate(LATEST, "USD", "CHF", Decimal("2"), "b1")],
    )
    yield repo
    repo.close()


@pytest.fixture
def reports(ledger: SqliteLedgerRepository) -> ReportService:
    return ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock(), ACCOUNTS)


@pytest.fixture
def client(reports: ReportService) -> Iterator[TestClient]:
    app = create_app(reports, FixedClock(), "CHF", members=MEMBERS, port=PORT)
    with TestClient(app, base_url=LOCAL) as test_client:
        yield test_client


def dec(text: str) -> Decimal:
    return Decimal(text)


# Household: balances 1000+600+400+80*2 = 2160, positions 800+400 = 1200.
# Ann: 1000 + 400*0.5 + 80*0.25*2 + 800 + 200*0.25*2 = 1000+200+40+800+100.
# Bob: 600 + 200 + 40 + 100.
def test_net_worth_household_counts_every_account_once_at_full_value(
    reports: ReportService,
) -> None:
    worth = reports.net_worth(LATEST)
    assert worth.total == money("3360", "CHF")
    assert worth.by_owner == {
        "ann": money("1800", "CHF"),
        "bob": money("600", "CHF"),
        "joint": money("960", "CHF"),
    }


@pytest.mark.parametrize(("member", "expected"), [("ann", "2140"), ("bob", "940")])
def test_net_worth_member_view_counts_own_plus_joint_at_share(
    reports: ReportService, member: str, expected: str
) -> None:
    worth = reports.net_worth(LATEST, member)
    assert worth.total == money(expected, "CHF")
    assert worth.by_owner == {}


def test_net_worth_member_view_scales_type_and_currency_breakdowns(reports: ReportService) -> None:
    worth = reports.net_worth(LATEST, "bob")
    assert worth.by_type["investments"] == money("100", "CHF")
    assert worth.by_type["cash"] == money("840", "CHF")
    assert worth.by_currency == {"CHF": money("800", "CHF"), "USD": money("140", "CHF")}


def test_net_worth_member_view_lists_only_own_accounts_as_not_included(
    ledger: SqliteLedgerRepository,
) -> None:
    extra_bob = Account("bank-bob2", "bank", "Bob Card", "bob", "CHF", "card")
    extra_ann = Account("bank-ann2", "bank", "Ann Card", "ann", "CHF", "card")
    service = ReportService(
        ledger, LedgerFxRates(ledger), "CHF", FixedClock(), [*ACCOUNTS, extra_bob, extra_ann]
    )
    assert service.net_worth(LATEST).not_included == ["Ann Card", "Bob Card"]
    assert service.net_worth(LATEST, "bob").not_included == ["Bob Card"]


def test_net_worth_member_view_flags_stale_only_for_accounts_in_view(
    reports: ReportService,
) -> None:
    # Every account's latest snapshot is LATEST, so all are stale once the shown date is 13 days on.
    assert reports.net_worth(TODAY).stale_accounts == []
    stale = reports.net_worth(date(2025, 4, 10))
    assert stale.stale_accounts == [
        "Ann Bank",
        "Ann Broker",
        "Bob Bank",
        "Joint Bank",
        "Joint Broker",
    ]
    assert reports.net_worth(date(2025, 4, 10), "bob").stale_accounts == [
        "Bob Bank",
        "Joint Bank",
        "Joint Broker",
    ]


def test_net_worth_member_without_accounts_counts_only_joint_shares(
    reports: ReportService,
) -> None:
    assert reports.net_worth(LATEST, "nobody").total == money("340", "CHF")


def test_net_worth_series_per_member_scales_each_point(reports: ReportService) -> None:
    household = [(p.as_of, p.total.amount) for p in reports.net_worth_series()]
    ann = [(p.as_of, p.total.amount) for p in reports.net_worth_series(member="ann")]
    bob = [(p.as_of, p.total.amount) for p in reports.net_worth_series(member="bob")]
    assert household == [(FIRST, dec("600")), (LATEST, dec("3360"))]
    assert ann == [(FIRST, dec("550")), (LATEST, dec("2140"))]
    assert bob == [(FIRST, dec("50")), (LATEST, dec("940"))]


def test_holdings_household_rows_are_unscaled_and_unlabelled_by_share(
    reports: ReportService,
) -> None:
    holdings = reports.holdings(LATEST)
    rows = {r.symbol: r for r in holdings.rows}
    assert holdings.total == money("1200", "CHF")
    assert rows["BBB"].quantity == dec("10")
    assert rows["BBB"].value.base == money("400", "CHF")
    assert rows["BBB"].owner == "joint" and rows["BBB"].account_share is None


def test_holdings_member_view_scales_rows_and_computes_share_within_view(
    reports: ReportService,
) -> None:
    holdings = reports.holdings(LATEST, "ann")
    rows = {r.symbol: r for r in holdings.rows}
    assert holdings.total == money("900", "CHF")
    joint = rows["BBB"]
    assert joint.account_share == dec("0.25")
    assert joint.quantity == dec("2.5")
    assert joint.value.native == money("50", "USD")
    assert joint.value.base == money("100", "CHF")
    assert joint.cost is not None and joint.cost.base == money("50", "CHF")
    assert joint.gain == money("50", "CHF")
    assert joint.gain_pct == dec("1")
    assert joint.share == dec("100") / dec("900")
    assert rows["AAA"].account_share is None
    assert rows["AAA"].share == dec("800") / dec("900")
    assert holdings.by_asset_class == {
        AssetClass.FUND: money("100", "CHF"),
        AssetClass.STOCK: money("800", "CHF"),
    }
    assert holdings.by_currency == {"USD": money("900", "CHF")}


def test_holdings_member_without_positions_returns_only_joint_share(
    reports: ReportService,
) -> None:
    holdings = reports.holdings(LATEST, "bob")
    assert [r.symbol for r in holdings.rows] == ["BBB"]
    assert holdings.total == money("100", "CHF")
    assert holdings.rows[0].share == dec("1")


def test_cash_household_rows_count_each_account_at_full_value(reports: ReportService) -> None:
    view = reports.cash(LATEST)
    assert view.total == money("2160", "CHF")
    assert len(view.rows) == 4


def test_cash_member_view_scales_balances_and_labels_joint_share(reports: ReportService) -> None:
    view = reports.cash(LATEST, "ann")
    rows = {r.account_alias: r for r in view.rows}
    assert set(rows) == {"Ann Bank", "Joint Bank", "Joint Broker"}
    assert view.total == money("1240", "CHF")
    assert rows["Joint Bank"].balance.native == money("200", "CHF")
    assert rows["Joint Bank"].account_share == dec("0.5")
    assert rows["Joint Broker"].balance.native == money("20", "USD")
    assert rows["Joint Broker"].balance.base == money("40", "CHF")
    assert rows["Joint Broker"].account_share == dec("0.25")
    assert rows["Ann Bank"].account_share is None


def test_net_worth_joint_account_without_configured_share_counts_half(
    ledger: SqliteLedgerRepository,
) -> None:
    unconfigured = Account("bank-joint", "bank", "Joint Bank", "joint", "CHF", "bank")
    service = ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock(), [unconfigured])
    rows = {r.account_alias: r for r in service.cash(LATEST, "bob").rows}
    assert rows["Joint Bank"].balance.native == money("200", "CHF")
    assert rows["Joint Bank"].account_share == dec("0.5")


def test_net_worth_page_member_view_hides_by_owner_and_labels_selection(
    client: TestClient,
) -> None:
    household = client.get("/").text
    assert "By owner" in household and "Showing the household" in household
    assert "3,360.00" in household
    member = client.get("/", params={"member": "ann"}).text
    assert "By owner" not in member
    assert "Showing ann" in member
    assert "2,140.00" in member and "3,360.00" not in member


def test_investments_page_member_view_labels_joint_rows_with_share(client: TestClient) -> None:
    member = client.get("/investments", params={"member": "ann"}).text
    assert 'class="joint">joint 25' in member
    household = client.get("/investments").text
    assert 'class="joint">joint</span>' in household


def test_cash_page_member_view_labels_joint_rows_with_share(client: TestClient) -> None:
    member = client.get("/cash", params={"member": "bob"}).text
    assert 'class="joint">joint 50' in member
    assert "Ann Bank" not in member


@pytest.mark.parametrize("path", ["/", "/investments", "/cash", "/api/v1/net-worth/series"])
@pytest.mark.parametrize("name", ["zed<b>", "joint"])
def test_member_selector_unknown_member_returns_404_without_echo(
    client: TestClient, path: str, name: str
) -> None:
    response = client.get(path, params={"member": name})
    assert response.status_code == 404
    assert name not in response.text
    assert response.json() == {"detail": "unknown household member"}


def test_member_selector_empty_value_returns_404(client: TestClient) -> None:
    assert client.get("/cash", params={"member": ""}).status_code == 404


def test_member_selector_links_keep_selection_in_nav_and_chart(client: TestClient) -> None:
    page = client.get("/", params={"member": "bob"}).text
    assert 'href="/?member=bob"' in page
    assert 'href="/investments?member=bob"' in page
    assert 'href="/cash?member=bob"' in page
    assert 'data-member="bob"' in page
    assert 'href="/">Household</a>' in page
    assert 'href="/?member=ann"' in page
    assert 'class="active" aria-current="page">bob</a>' in page


def test_member_selector_household_view_marks_household_and_has_no_member_in_links(
    client: TestClient,
) -> None:
    page = client.get("/cash").text
    assert 'href="/cash" class="active" aria-current="page">Household</a>' in page
    assert 'href="/investments"' in page
    assert 'data-member=""' in client.get("/").text


def test_series_endpoint_member_returns_scaled_points(client: TestClient) -> None:
    body = client.get("/api/v1/net-worth/series", params={"range": "All", "member": "bob"}).json()
    assert [(p["date"], Decimal(p["total"])) for p in body["points"]] == [
        ("2025-03-01", dec("50")),
        ("2025-03-28", dec("940")),
    ]
    household = client.get("/api/v1/net-worth/series", params={"range": "All"}).json()
    assert Decimal(household["points"][-1]["total"]) == dec("3360")


# Config validation

FAMFIN_TOML = """\
schema_version = 1
base_currency = "CHF"

[household]
members = {members}
"""

BANK_TOML = """\
[demo-bank]
name = "Demo Bank"
country = "CH"

[[demo-bank.accounts]]
alias = "Main"
owner = "{owner}"
currency = "CHF"
match = "1234"
{extra}
"""


def load(
    tmp_path: Path, *, owner: str, extra: str = "", members: str = '["ann", "bob"]'
) -> FamfinConfig:
    config = tmp_path / "config"
    config.mkdir()
    (config / "famfin.toml").write_text(FAMFIN_TOML.format(members=members), encoding="utf-8")
    (config / "banks.toml").write_text(BANK_TOML.format(owner=owner, extra=extra), encoding="utf-8")
    return FamfinConfig(tmp_path)


def test_config_joint_account_without_share_defaults_to_half(tmp_path: Path) -> None:
    assert load(tmp_path, owner="joint").accounts[0].share == dec("0.5")


def test_config_member_account_has_no_share(tmp_path: Path) -> None:
    assert load(tmp_path, owner="ann").accounts[0].share is None


@pytest.mark.parametrize(
    ("literal", "expected"),
    [("0.3", "0.3"), ('"0.25"', "0.25"), ("1", "1"), ("0.1", "0.1"), ("1.0", "1.0")],
)
def test_config_share_toml_number_or_string_reads_as_exact_decimal(
    tmp_path: Path, literal: str, expected: str
) -> None:
    config = load(tmp_path, owner="joint", extra=f"share = {literal}")
    assert config.accounts[0].share == dec(expected)
    assert str(config.accounts[0].share) == expected


def test_config_owner_not_member_or_joint_names_file_and_field_without_value(
    tmp_path: Path,
) -> None:
    with pytest.raises(ConfigError, match=r"banks.toml: \[demo-bank\] accounts.0.owner") as caught:
        load(tmp_path, owner="zed")
    assert "zed" not in str(caught.value)


def test_config_share_on_member_account_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"banks.toml: \[demo-bank\] accounts.0.share: only"):
        load(tmp_path, owner="ann", extra="share = 0.5")


@pytest.mark.parametrize("literal", ["0", "0.0", "-0.5", "1.5", "2", '"abc"', '"nan"', "true"])
def test_config_share_out_of_range_or_malformed_is_refused(tmp_path: Path, literal: str) -> None:
    with pytest.raises(ConfigError, match=r"banks.toml: \[demo-bank\] accounts.0.share") as caught:
        load(tmp_path, owner="joint", extra=f"share = {literal}")
    assert "abc" not in str(caught.value)


def test_config_joint_as_member_name_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"famfin.toml: \[household\] members"):
        load(tmp_path, owner="ann", members='["ann", "joint"]')


# Ann has data from the first date; Bob only from the later one. Ann also holds EUR with no rate.
LATER = date(2025, 3, 20)
ANN_EUR = Account("bank-ann-eur", "bank", "Ann Euro", "ann", "EUR", "bank")


class AprilClock:
    def today(self) -> date:
        return date(2025, 4, 5)


@pytest.fixture
def late_start_client(tmp_path: Path) -> Iterator[TestClient]:
    repo = SqliteLedgerRepository(tmp_path / "late" / "famfin.db")
    accounts = [ANN_BANK, BOB_BANK, ANN_EUR]
    repo.save_batch(
        batch(1, sha="1" * 64),
        [],
        [balance(ANN_BANK, FIRST, "500", "CHF")],
        [],
        accounts,
        rates=[],
    )
    repo.save_batch(
        batch(2, sha="2" * 64),
        [],
        [
            balance(ANN_BANK, LATER, "600", "CHF"),
            balance(BOB_BANK, LATER, "700", "CHF"),
            balance(ANN_EUR, LATER, "10", "EUR"),
        ],
        [],
        accounts,
        rates=[],
    )
    clock = AprilClock()
    service = ReportService(repo, LedgerFxRates(repo), "CHF", clock, accounts)
    app = create_app(service, clock, "CHF", members=MEMBERS, port=PORT)
    with TestClient(app, base_url=LOCAL) as test_client:
        yield test_client
    repo.close()


def series(client: TestClient, member: str, selected: str) -> list[tuple[str, Decimal, bool]]:
    params = {"range": selected, "member": member}
    body = client.get("/api/v1/net-worth/series", params=params).json()
    return [(p["date"], Decimal(p["total"]), p["range_start"]) for p in body["points"]]


def test_net_worth_series_member_starting_later_has_no_leading_zero_points(
    late_start_client: TestClient,
) -> None:
    assert series(late_start_client, "bob", "All") == [("2025-03-20", dec("700"), False)]
    assert series(late_start_client, "ann", "All") == [
        ("2025-03-01", dec("500"), False),
        ("2025-03-20", dec("600"), False),
    ]


def test_series_endpoint_range_anchor_follows_the_members_own_data(
    late_start_client: TestClient,
) -> None:
    # The 1M range starts 2025-03-05: Ann has data before it (anchor), Bob does not (no anchor).
    assert series(late_start_client, "ann", "1M") == [
        ("2025-03-05", dec("500"), True),
        ("2025-03-20", dec("600"), False),
    ]
    assert series(late_start_client, "bob", "1M") == [("2025-03-20", dec("700"), False)]


def test_net_worth_member_view_scopes_fx_warnings_to_the_owners_view(
    late_start_client: TestClient,
) -> None:
    assert "EUR/CHF" in late_start_client.get("/cash", params={"member": "ann"}).text
    assert "EUR/CHF" not in late_start_client.get("/cash", params={"member": "bob"}).text
    assert "EUR/CHF" in late_start_client.get("/cash").text
