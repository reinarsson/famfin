from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from ledger_helpers import batch

from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.app.reports import ReportService
from famfin.domain.model import (
    Account,
    AccountValuation,
    AssetClass,
    FxRate,
    Instrument,
    PositionSnapshot,
)
from famfin.domain.money import Money
from famfin.web.app import create_app
from famfin.web.pie import MAX_PIE_SLICES
from famfin.web.security import CONTENT_SECURITY_POLICY

# Fictional data. Base CHF. Two sources with positions, one with an account valuation.
TODAY = date(2025, 3, 31)
PORT = 8000
LOCAL = f"http://127.0.0.1:{PORT}"
SOURCE_NAMES = {"broker-a": "Zeta Broker", "broker-b": "Alpha Broker", "fund-c": "Fund C"}

A_ANN = Account("broker-a-ann", "broker-a", "A Ann", "ann", "CHF", "brokerage")
B_BOB = Account("broker-b-bob", "broker-b", "B Bob", "bob", "CHF", "brokerage")
B_JOINT = Account(
    "broker-b-joint", "broker-b", "B Joint", "joint", "CHF", "brokerage", share=Decimal("0.5")
)
C_MANAGED = Account("fund-c-main", "fund-c", "C Managed", "ann", "CHF", "managed")
D_EMPTY = Account("broker-d-none", "broker-d", "D None", "ann", "CHF", "brokerage")
ACCOUNTS = [A_ANN, B_BOB, B_JOINT, C_MANAGED, D_EMPTY]
MEMBERS = ("ann", "bob")


class FixedClock:
    def today(self) -> date:
        return TODAY


def position(
    account: Account,
    symbol: str,
    value: str,
    cost: str | None = None,
    currency: str = "CHF",
) -> PositionSnapshot:
    return PositionSnapshot(
        account_id=account.id,
        as_of=TODAY,
        instrument=Instrument(symbol, None, AssetClass.STOCK, currency),
        quantity=Decimal("10"),
        price=Money(Decimal(value) / 10, currency),
        market_value=Money(Decimal(value), currency),
        cost_basis=None if cost is None else Money(Decimal(cost), currency),
        batch_id="b1",
    )


Seed = Callable[..., None]


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[SqliteLedgerRepository]:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    yield repo
    repo.close()


@pytest.fixture
def seed(ledger: SqliteLedgerRepository) -> Seed:
    def save(
        positions: list[PositionSnapshot],
        valuations: list[AccountValuation] | None = None,
        rates: list[FxRate] | None = None,
    ) -> None:
        ledger.save_batch(
            batch(1, sha="1" * 64),
            [],
            [],
            positions,
            ACCOUNTS,
            rates=rates or [],
            valuations=valuations or [],
        )

    return save


@pytest.fixture
def client(ledger: SqliteLedgerRepository) -> Iterator[TestClient]:
    reports = ReportService(
        ledger, LedgerFxRates(ledger), "CHF", FixedClock(), ACCOUNTS, SOURCE_NAMES
    )
    app = create_app(reports, FixedClock(), "CHF", members=MEMBERS, port=PORT)
    with TestClient(app, base_url=LOCAL) as test_client:
        yield test_client


def two_sources(seed: Seed) -> None:
    seed(
        [
            position(A_ANN, "AAA", "300", "200"),
            position(A_ANN, "AAB", "100", "100"),
            position(B_BOB, "BBB", "400", "500"),
            position(B_JOINT, "BBJ", "200", None),
        ]
    )


def pie_of(page: str) -> dict[str, object]:
    match = re.search(r'<script type="application/json" id="pie-data">(.*?)</script>', page, re.S)
    assert match is not None
    data: dict[str, object] = json.loads(match.group(1))
    return data


def slices_of(page: str) -> list[dict[str, object]]:
    slices: list[dict[str, object]] = pie_of(page)["slices"]  # type: ignore[assignment]
    return slices


def tab_hrefs(page: str) -> list[tuple[str, str]]:
    nav = re.search(r'<nav class="tabs".*?</nav>', page, re.S)
    assert nav is not None
    return re.findall(r'<a href="([^"]*)"[^>]*>([^<]*)</a>', nav.group(0))


def row_of(page: str, symbol: str) -> str:
    rows = re.findall(r"<tr>.*?</tr>", page, re.S)
    return next(r for r in rows if f"<td>{symbol}</td>" in r)


def test_investments_page_two_sources_lists_all_then_tabs_by_name(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    page = client.get("/investments").text
    assert tab_hrefs(page) == [
        ("/investments", "All"),
        ("/investments?source=broker-b", "Alpha Broker"),
        ("/investments?source=broker-a", "Zeta Broker"),
    ]
    assert "<td>Zeta Broker</td>" in page and "<td>Alpha Broker</td>" in page


def test_investments_page_source_without_holdings_has_no_tab(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    names = [name for _, name in tab_hrefs(client.get("/investments").text)]
    assert "D None" not in names and "broker-d" not in names


def test_investments_page_unconfigured_source_name_shows_the_id(
    ledger: SqliteLedgerRepository, seed: Seed
) -> None:
    two_sources(seed)
    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock(), ACCOUNTS)
    with TestClient(create_app(reports, FixedClock(), "CHF", port=PORT), base_url=LOCAL) as c:
        assert [n for _, n in tab_hrefs(c.get("/investments").text)] == [
            "All",
            "broker-a",
            "broker-b",
        ]


def test_investments_page_source_filters_rows_total_and_share(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    page = client.get("/investments?source=broker-a").text
    assert "AAA" in page and "AAB" in page and "BBB" not in page and "BBJ" not in page
    assert '<p class="big"><span class="num">400.00 CHF</span>' in page
    assert "75.00%" in row_of(page, "AAA") and "25.00%" in row_of(page, "AAB")
    assert "Alpha Broker</a>" in page
    assert 'aria-current="page">Zeta Broker' in page


def test_investments_page_source_narrows_allocation_and_data_as_of(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    page = client.get("/investments?source=broker-b").text
    # 400 + joint 200 at 100% in the household view.
    assert '<span class="num">600.00 CHF</span>' in page
    assert "Data as of <strong>2025-03-31</strong>" in page


def test_investments_page_source_and_member_together_weight_joint_and_keep_both_links(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    page = client.get("/investments?source=broker-b&member=bob").text
    assert "BBB" in page and "BBJ" in page and "AAA" not in page
    # 400 + joint 200 * 0.5.
    assert '<span class="num">500.00 CHF</span>' in page
    assert "80.00%" in row_of(page, "BBB") and "20.00%" in row_of(page, "BBJ")
    assert ("/investments?source=broker-b&amp;member=bob", "Alpha Broker") in tab_hrefs(page)
    assert 'href="/investments?member=bob">All' in page
    assert re.search(r'href="/investments\?member=ann&amp;source=broker-b"', page)
    assert re.search(r'href="/investments\?source=broker-b"[^>]*>Household', page)


def test_investments_page_member_view_lists_only_sources_with_rows_for_the_member(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    page = client.get("/investments?member=bob").text
    assert [n for _, n in tab_hrefs(page)] == ["All", "Alpha Broker"]
    assert "/investments?source=broker-b&amp;member=bob" in page


def test_member_links_other_pages_given_source_param_carry_no_source(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    assert "source=" not in client.get("/cash?source=broker-a").text
    assert "source=" not in client.get("/?source=broker-a").text


def test_investments_page_unknown_source_returns_404_without_echo(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    response = client.get("/investments?source=secret-bank")
    assert response.status_code == 404
    assert "secret-bank" not in response.text
    assert response.json() == {"detail": "unknown source"}
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY


def test_investments_page_known_source_without_holdings_shows_empty_state(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    page = client.get("/investments?source=broker-d").text
    assert "No holdings for this source" in page
    assert '<span class="num">0.00 CHF</span>' in page
    assert 'id="pie-data"' not in page and "investments.js" not in page


def test_investments_page_configured_source_without_data_returns_200(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    assert client.get("/investments?source=fund-c").status_code == 200


def test_investments_page_source_scoped_warnings_and_stale_cover_only_that_source(
    client: TestClient, seed: Seed
) -> None:
    seed([position(A_ANN, "AAA", "100"), position(B_BOB, "BBB", "10", currency="EUR")])
    page_a = client.get("/investments?source=broker-a").text
    page_b = client.get("/investments?source=broker-b").text
    assert "no FX rate" not in page_a and "Incomplete" not in page_a
    assert "no FX rate EUR/CHF" in page_b and "Incomplete" in page_b


def test_investments_page_gain_cells_get_sign_classes(client: TestClient, seed: Seed) -> None:
    seed(
        [
            position(A_ANN, "UPP", "150", "100"),
            position(A_ANN, "DWN", "80", "100"),
            position(A_ANN, "FLT", "100", "100"),
            position(A_ANN, "NOC", "100", None),
        ]
    )
    page = client.get("/investments").text
    up, down = row_of(page, "UPP"), row_of(page, "DWN")
    assert up.count('class="num gain-pos"') == 2 and "50.00" in up and "50.00%" in up
    assert down.count('class="num gain-neg"') == 2 and "-20.00" in down and "-20.00%" in down
    for symbol in ("FLT", "NOC"):
        row = row_of(page, symbol)
        assert "gain-pos" not in row and "gain-neg" not in row
    assert 'class="num "' in row_of(page, "FLT")


def test_investments_page_valuation_loss_gets_negative_class(
    client: TestClient, seed: Seed
) -> None:
    valuation = AccountValuation(
        C_MANAGED.id, TODAY, Money(Decimal("90"), "CHF"), Money(Decimal("100"), "CHF"), "b1"
    )
    seed([], valuations=[valuation])
    page = client.get("/investments?source=fund-c").text
    assert "gain-neg" in page and "gain-pos" not in page
    assert "<td>Fund C</td>" in page


def test_pie_data_orders_slices_by_value_descending_with_server_strings(
    client: TestClient, seed: Seed
) -> None:
    seed(
        [
            position(A_ANN, "SML", "100"),
            position(A_ANN, "BIG", "300"),
            position(B_BOB, "MID", "200"),
        ]
    )
    page = client.get("/investments").text
    slices = slices_of(page)
    assert [s["label"] for s in slices] == ["BIG", "MID", "SML"]
    assert [s["value"] for s in slices] == ["300", "200", "100"]
    assert slices[0]["tooltip"] == "BIG: 300.00 CHF (50.00%)"
    assert pie_of(page)["currency"] == "CHF"
    assert 'src="/static/investments.js"' in page and 'id="holdings-pie"' in page
    assert "swatch-0" in page and "BIG: 300.00 CHF (50.00%)" in page


def test_pie_data_tab_covers_only_its_source(client: TestClient, seed: Seed) -> None:
    two_sources(seed)
    slices = slices_of(client.get("/investments?source=broker-a").text)
    assert [s["label"] for s in slices] == ["AAA", "AAB"]
    assert slices[0]["tooltip"] == "AAA: 300.00 CHF (75.00%)"


def test_pie_data_more_than_the_cap_groups_the_smallest_into_other(
    client: TestClient, seed: Seed
) -> None:
    seed([position(A_ANN, f"S{n:02d}", str(n * 10)) for n in range(1, 14)])
    page = client.get("/investments").text
    slices = slices_of(page)
    assert len(slices) == MAX_PIE_SLICES
    assert [s["label"] for s in slices[:3]] == ["S13", "S12", "S11"]
    assert slices[-1]["label"] == "Other" and slices[-1]["value"] == "30"
    assert slices[-2]["label"] == "S03"
    assert "swatch-other" in page


def test_pie_data_exactly_the_cap_has_no_other_slice(client: TestClient, seed: Seed) -> None:
    seed([position(A_ANN, f"S{n:02d}", str(n * 10)) for n in range(1, 13)])
    labels = [s["label"] for s in slices_of(client.get("/investments").text)]
    assert len(labels) == MAX_PIE_SLICES and "Other" not in labels


def test_pie_swatch_classes_twelve_slices_each_have_a_stylesheet_rule(
    client: TestClient, seed: Seed
) -> None:
    seed([position(A_ANN, f"S{n:02d}", str(n * 10)) for n in range(1, 13)])
    slices = slices_of(client.get("/investments").text)
    assert [s["swatch_class"] for s in slices] == [f"swatch-{i}" for i in range(MAX_PIE_SLICES)]
    defined = set(re.findall(r"\.(swatch-[\w]+)\s*\{", client.get("/static/app.css").text))
    assert {f"swatch-{i}" for i in range(MAX_PIE_SLICES)} | {"swatch-other"} <= defined
    page = client.get("/investments").text
    assert f'class="swatch swatch-{MAX_PIE_SLICES - 1}"' in page


def test_pie_data_rows_without_rate_or_with_non_positive_value_are_left_out_with_notes(
    client: TestClient, seed: Seed
) -> None:
    seed(
        [
            position(A_ANN, "OKK", "100"),
            position(A_ANN, "NOR", "50", currency="EUR"),
            position(A_ANN, "NRT", "70", currency="EUR"),
            position(A_ANN, "NEG", "-20"),
            position(A_ANN, "ZER", "0"),
        ]
    )
    page = client.get("/investments").text
    assert [s["label"] for s in slices_of(page)] == ["OKK"]
    assert "2 holdings without a rate are not shown" in page
    assert "2 holdings with a value of zero or less are not shown" in page
    assert "NOR" in page and "NEG" in page  # the table still holds everything


def test_pie_data_one_excluded_holding_note_is_singular(client: TestClient, seed: Seed) -> None:
    seed([position(A_ANN, "OKK", "100"), position(A_ANN, "NOR", "50", currency="EUR")])
    assert "1 holding without a rate is not shown" in client.get("/investments").text


def test_pie_data_all_rows_excluded_shows_notes_but_no_chart(
    client: TestClient, seed: Seed
) -> None:
    seed([position(A_ANN, "NOR", "50", currency="EUR")])
    page = client.get("/investments").text
    assert "1 holding without a rate is not shown" in page
    assert 'id="pie-data"' not in page and "investments.js" not in page


def test_pie_data_account_valuation_row_is_a_slice_labelled_by_alias(
    client: TestClient, seed: Seed
) -> None:
    valuation = AccountValuation(C_MANAGED.id, TODAY, Money(Decimal("500"), "CHF"), None, "b1")
    seed([position(A_ANN, "AAA", "100")], valuations=[valuation])
    slices = slices_of(client.get("/investments").text)
    assert [(s["label"], s["value"]) for s in slices] == [("C Managed", "500"), ("AAA", "100")]


def test_pie_data_foreign_currency_holding_uses_the_base_value(
    client: TestClient, seed: Seed
) -> None:
    seed(
        [position(A_ANN, "USD", "100", currency="USD")],
        rates=[FxRate(TODAY, "USD", "CHF", Decimal("0.9"), "b1")],
    )
    assert slices_of(client.get("/investments").text)[0]["value"] == "90.0"


def test_investments_page_security_headers_present_and_no_inline_script(
    client: TestClient, seed: Seed
) -> None:
    two_sources(seed)
    response = client.get("/investments?source=broker-a")
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert response.headers["cache-control"] == "no-store"
    page = response.text
    executable = re.findall(
        r"<script(?![^>]*type=\"application/json\")[^>]*>(.*?)</script>", page, re.S
    )
    assert executable and all(body == "" for body in executable)
    assert " style=" not in page and " onclick=" not in page
    assert "https://" not in page and "http://" not in page


def test_static_investments_script_requested_returns_200_without_urls(client: TestClient) -> None:
    response = client.get("/static/investments.js")
    assert response.status_code == 200 and "http" not in response.text


def test_pie_data_markup_in_labels_cannot_close_the_data_block_and_round_trips(
    client: TestClient, seed: Seed
) -> None:
    seed([position(A_ANN, "S</script>&", "100")])
    page = client.get("/investments").text
    block = re.search(r'<script type="application/json" id="pie-data">.*?</script>', page, re.S)
    assert block is not None and block.group(0).count("</script>") == 1
    assert page.count("</script>") == 3
    assert [s["label"] for s in slices_of(page)] == ["S</script>&"]
    assert "S</script>&" not in page


def test_pie_data_valuation_alias_with_markup_round_trips(
    ledger: SqliteLedgerRepository,
) -> None:
    tricky = Account("fund-c-x", "fund-c", "</script> & <b>", "ann", "CHF", "managed")
    valuation = AccountValuation(tricky.id, TODAY, Money(Decimal("5"), "CHF"), None, "b1")
    ledger.save_batch(
        batch(1, sha="1" * 64), [], [], [], [tricky], rates=[], valuations=[valuation]
    )
    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock(), [tricky])
    with TestClient(create_app(reports, FixedClock(), "CHF", port=PORT), base_url=LOCAL) as c:
        page = c.get("/investments").text
    assert [s["label"] for s in slices_of(page)] == ["</script> & <b>"]
    assert page.count("</script>") == 3


def test_investments_page_configured_source_named_unknown_does_not_merge_with_unknown_accounts(
    ledger: SqliteLedgerRepository,
) -> None:
    configured = Account("unknown-acc", "unknown", "Cfg", "ann", "CHF", "brokerage")
    stray = Account("stray", "gone", "Stray", "ann", "CHF", "brokerage")
    ledger.save_batch(
        batch(1, sha="1" * 64),
        [],
        [],
        [position(configured, "CFG", "100"), position(stray, "STR", "50")],
        [configured, stray],
        rates=[],
    )
    reports = ReportService(
        ledger, LedgerFxRates(ledger), "CHF", FixedClock(), [configured], {"unknown": "Named"}
    )
    holdings = reports.holdings(TODAY)
    by_symbol = {row.symbol: (row.source_id, row.source_name) for row in holdings.rows}
    assert by_symbol["CFG"] == ("unknown", "Named")
    assert by_symbol["STR"] == ("gone", "gone")
    assert [(t.id, t.name) for t in holdings.tabs] == [("unknown", "Named"), ("gone", "gone")]
    assert [r.symbol for r in reports.holdings(TODAY, source="unknown").rows] == ["CFG"]
