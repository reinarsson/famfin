from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ledger_helpers import batch

from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.app.reports import ReportService
from famfin.domain.model import (
    Account,
    AssetClass,
    BalanceSnapshot,
    FxRate,
    Instrument,
    PositionSnapshot,
)
from famfin.domain.money import Money
from famfin.ports import LedgerError
from famfin.web import app as web_app
from famfin.web.app import create_app
from famfin.web.security import CONTENT_SECURITY_POLICY

# Fictional data only. Base currency CHF; the GBP balance has no rate.
TODAY = date(2025, 3, 31)
PORT = 8000
LOCAL = f"http://127.0.0.1:{PORT}"

ANN = Account("bank-main", "bank", "Main", "ann", "CHF", "bank")
BOB = Account("broker-b", "broker", "Broker B", "bob", "USD", "broker")
CARD = Account("card-c", "card", "Card", "ann", "CHF", "card")
UNUSED = Account("bank-unused", "bank", "Unused", "bob", "CHF", "bank")


class FixedClock:
    def today(self) -> date:
        return TODAY


def money(text: str, currency: str) -> Money:
    return Money(Decimal(text), currency)


def balance(account: Account, day: date, amount: str, currency: str = "CHF") -> BalanceSnapshot:
    return BalanceSnapshot(account.id, day, money(amount, currency), "b1")


def position(
    symbol: str, value: str, cost: str | None, asset_class: AssetClass
) -> PositionSnapshot:
    return PositionSnapshot(
        account_id=BOB.id,
        as_of=TODAY,
        instrument=Instrument(symbol, None, asset_class, "USD"),
        quantity=Decimal("10"),
        price=money(str(Decimal(value) / 10), "USD"),
        market_value=money(value, "USD"),
        cost_basis=None if cost is None else money(cost, "USD"),
        batch_id="b1",
    )


def seed(
    ledger: SqliteLedgerRepository,
    number: int,
    *,
    balances: list[BalanceSnapshot] | None = None,
    positions: list[PositionSnapshot] | None = None,
    rates: list[FxRate] | None = None,
) -> None:
    ledger.save_batch(
        batch(number, sha=str(number) * 64),
        [],
        balances or [],
        positions or [],
        [ANN, BOB, CARD],
        rates=rates or [],
    )


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[SqliteLedgerRepository]:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    seed(repo, 1, balances=[balance(ANN, date(2024, 11, 15), "100")])
    seed(repo, 2, balances=[balance(ANN, date(2025, 1, 15), "200")])
    seed(repo, 3, balances=[balance(ANN, date(2025, 2, 28), "300")])
    seed(repo, 4, balances=[balance(CARD, date(2025, 3, 1), "50")])
    seed(
        repo,
        5,
        balances=[
            balance(ANN, date(2025, 3, 28), "1234.50"),
            balance(ANN, date(2025, 3, 28), "40", "EUR"),
            balance(ANN, date(2025, 3, 28), "10", "GBP"),
        ],
        rates=[
            FxRate(date(2025, 3, 28), "EUR", "CHF", Decimal("0.5"), "b1"),
            FxRate(date(2025, 3, 28), "CHF", "USD", Decimal("4"), "b1"),
        ],
    )
    seed(
        repo,
        6,
        positions=[
            position("AAA", "400", "300", AssetClass.STOCK),
            position("BBB", "200", None, AssetClass.FUND),
        ],
    )
    yield repo
    repo.close()


@pytest.fixture
def client(ledger: SqliteLedgerRepository) -> Iterator[TestClient]:
    reports = ReportService(
        ledger, LedgerFxRates(ledger), "CHF", FixedClock(), [ANN, BOB, CARD, UNUSED]
    )
    app = create_app(reports, FixedClock(), "CHF", port=PORT)
    with TestClient(app, base_url=LOCAL) as test_client:
        yield test_client


def test_net_worth_page_seeded_ledger_shows_totals_flags_and_warnings(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    page = response.text
    # cash 1234.50 + 40*0.5 + 50, investments 600/4
    assert "1,454.50 CHF" in page
    assert "Data as of <strong>2025-03-31</strong>" in page
    assert "Stale accounts" in page and "Card" in page
    assert "no FX rate GBP/CHF" in page
    assert 'class="incomplete"' in page and "Incomplete:" in page
    assert "Not included in net worth" in page and "Unused" in page
    assert "By owner" in page and "By type" in page and "By currency" in page
    assert 'data-range="1M"' in page and 'data-range="YTD"' in page


def test_investments_page_seeded_ledger_shows_holdings_and_gain(
    client: TestClient,
) -> None:
    page = client.get("/investments").text
    assert "AAA" in page and "BBB" in page
    assert "Broker B" in page
    assert "100.00" in page and "75.00" in page and "25.00" in page
    assert "33.33%" in page and "66.67%" in page
    assert 'title="no cost basis"' in page
    assert "Allocation by asset class" in page and "FUND" in page
    assert "Data as of <strong>2025-03-31</strong>" in page


def test_cash_page_seeded_ledger_shows_balances_and_import_age(
    client: TestClient,
) -> None:
    page = client.get("/cash").text
    assert "1,234.50" in page
    assert "no exchange rate GBP/CHF; not included" in page
    assert "days ago" in page
    assert "Stale accounts" in page and "Card" in page
    assert "Data as of <strong>2025-03-28</strong>" in page
    assert "Incomplete" in page


@pytest.mark.parametrize(
    ("selected", "expected_dates"),
    [
        ("1M", ["2025-02-28", "2025-03-01", "2025-03-28", "2025-03-31"]),
        (
            "3M",
            ["2024-12-31", "2025-01-15", "2025-02-28", "2025-03-01", "2025-03-28", "2025-03-31"],
        ),
        (
            "YTD",
            ["2025-01-01", "2025-01-15", "2025-02-28", "2025-03-01", "2025-03-28", "2025-03-31"],
        ),
        (
            "All",
            [
                "2024-11-15",
                "2025-01-15",
                "2025-02-28",
                "2025-03-01",
                "2025-03-28",
                "2025-03-31",
            ],
        ),
    ],
)
def test_series_endpoint_each_range_filters_points_by_report_date(
    client: TestClient, selected: str, expected_dates: list[str]
) -> None:
    body = client.get("/api/v1/net-worth/series", params={"range": selected}).json()
    assert [p["date"] for p in body["points"]] == expected_dates
    assert body["range"] == selected and body["currency"] == "CHF"


def test_series_endpoint_one_month_returns_strings_change_and_flags(
    client: TestClient,
) -> None:
    body = client.get("/api/v1/net-worth/series", params={"range": "1M"}).json()
    totals = {p["date"]: p["total"] for p in body["points"]}
    assert Decimal(totals["2025-02-28"]) == Decimal("300")
    assert Decimal(totals["2025-03-31"]) == Decimal("1454.50")
    flags = {p["date"]: p["complete"] for p in body["points"]}
    assert body["points"][0]["total_display"] == "300.00"
    assert flags["2025-03-01"] is True and flags["2025-03-28"] is False
    change = body["change"]
    assert Decimal(change["amount"]) == Decimal("1154.50")
    assert Decimal(change["percent"]) == Decimal("384.8333")
    assert change["amount_display"] == "+1,154.50" and change["percent_display"] == "+384.83%"
    assert body["points"][-1]["total_display"] == "1,454.50"
    assert change["complete"] is False


def test_series_endpoint_single_point_returns_no_change(ledger: SqliteLedgerRepository) -> None:
    class EarlyClock:
        def today(self) -> date:
            return date(2024, 12, 1)

    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", EarlyClock())
    app = create_app(reports, EarlyClock(), "CHF", port=PORT)
    with TestClient(app, base_url=LOCAL) as test_client:
        body = test_client.get("/api/v1/net-worth/series", params={"range": "1M"}).json()
    assert [p["date"] for p in body["points"]] == ["2024-11-15"]
    assert body["change"] is None


def test_series_endpoint_no_range_defaults_to_three_months(client: TestClient) -> None:
    assert client.get("/api/v1/net-worth/series").json()["range"] == "3M"


def test_series_endpoint_invalid_range_returns_422_without_echo(client: TestClient) -> None:
    response = client.get("/api/v1/net-worth/series", params={"range": "5Y-secret"})
    assert response.status_code == 422
    assert "secret" not in response.text


def test_middleware_unknown_host_returns_400(client: TestClient) -> None:
    response = client.get("/", headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert "Content-Security-Policy" in response.headers


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000"])
def test_middleware_local_host_with_port_is_accepted(client: TestClient, host: str) -> None:
    assert client.get("/", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["127.0.0.1:9999", "localhost", "127.0.0.1.evil.example:8000"])
def test_middleware_wrong_port_or_lookalike_host_returns_400(client: TestClient, host: str) -> None:
    assert client.get("/", headers={"Host": host}).status_code == 400


@pytest.mark.parametrize("path", ["/", "/investments", "/cash", "/api/v1/net-worth/series"])
def test_middleware_any_path_sets_security_headers(client: TestClient, path: str) -> None:
    headers = client.get(path).headers
    assert headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["cache-control"] == "no-store"


def test_static_mount_known_files_return_200_and_unknown_404(client: TestClient) -> None:
    for name in ("chart.umd.min.js", "networth.js", "app.css", "LICENSE-chartjs.txt"):
        assert client.get(f"/static/{name}").status_code == 200
    assert client.get("/static/missing.js").status_code == 404


URL_PATTERN = re.compile(r"https?://", re.IGNORECASE)
VENDORED = "chart.umd.min.js"


def test_templates_and_own_static_files_contain_no_urls() -> None:
    web_dir = Path(web_app.__file__).parent
    offenders = [
        path.name
        for path in [*web_dir.glob("templates/*.html"), *web_dir.glob("static/*")]
        if path.name not in {VENDORED, "LICENSE-chartjs.txt"}
        and URL_PATTERN.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


@pytest.mark.parametrize("path", ["/", "/investments", "/cash"])
def test_pages_rendered_make_no_external_references(client: TestClient, path: str) -> None:
    page = client.get(path).text
    assert not URL_PATTERN.search(page)
    references = re.findall(r'(?:src|href)="([^"]*)"', page)
    assert all(ref.startswith("/") for ref in references)
    assert "<script>" not in page and " style=" not in page and " onclick=" not in page


def test_vendored_chart_file_keeps_license_banner() -> None:
    path = Path(web_app.__file__).parent / "static" / VENDORED
    assert path.read_text(encoding="utf-8").startswith("/*!\n * Chart.js v4.5.1")


class _BrokenReports:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def net_worth(self, as_of: date | None = None, member: str | None = None) -> Any:
        raise self._error

    def net_worth_series(
        self, start: date | None = None, end: date | None = None, member: str | None = None
    ) -> Any:
        raise self._error

    def holdings(self, as_of: date | None = None, member: str | None = None) -> Any:
        raise self._error

    def cash(self, as_of: date | None = None, member: str | None = None) -> Any:
        raise self._error


def test_ledger_error_handler_ledger_failure_returns_503_without_details() -> None:
    app = create_app(_BrokenReports(LedgerError("secret detail")), FixedClock(), "CHF")
    with TestClient(app, base_url=LOCAL) as test_client:
        response = test_client.get("/api/v1/net-worth/series")
    assert response.status_code == 503
    assert "secret" not in response.text


def test_unexpected_error_middleware_failure_returns_500_naming_only_the_type() -> None:
    app = create_app(_BrokenReports(KeyError("ABC")), FixedClock(), "CHF")
    with TestClient(app, base_url=LOCAL, raise_server_exceptions=False) as test_client:
        response = test_client.get("/cash")
    assert response.status_code == 500
    assert response.json() == {"detail": "internal error (KeyError)"}
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_unexpected_error_middleware_failure_logs_only_the_type_name(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(_BrokenReports(KeyError("ABC-secret")), FixedClock(), "CHF")
    with (
        caplog.at_level("ERROR"),
        TestClient(app, base_url=LOCAL, raise_server_exceptions=False) as test_client,
    ):
        test_client.get("/cash")
    records = [r for r in caplog.records if r.name == "famfin.web"]
    assert len(records) == 1
    assert "KeyError" in records[0].getMessage()
    assert records[0].exc_info is None
    assert "secret" not in caplog.text


def test_lifespan_shutdown_calls_the_hook(ledger: SqliteLedgerRepository) -> None:
    closed: list[bool] = []
    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock())
    app = create_app(reports, FixedClock(), "CHF", on_shutdown=lambda: closed.append(True))
    with TestClient(app, base_url=LOCAL):
        assert closed == []
    assert closed == [True]


def test_pages_empty_ledger_render_placeholders(tmp_path: Path) -> None:
    empty = SqliteLedgerRepository(tmp_path / "empty" / "famfin.db")
    reports = ReportService(empty, LedgerFxRates(empty), "CHF", FixedClock())
    with TestClient(create_app(reports, FixedClock(), "CHF"), base_url=LOCAL) as test_client:
        assert "No data imported yet" in test_client.get("/").text
        assert "No positions imported" in test_client.get("/investments").text
        assert "No balances imported" in test_client.get("/cash").text
        assert test_client.get("/api/v1/net-worth/series").json()["change"] is None
    empty.close()


def _raw_get(app: Any, host_headers: list[bytes]) -> int:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "path": "/cash",
        "raw_path": b"/cash",
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "headers": [(b"host", h) for h in host_headers],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", PORT),
    }
    asyncio.run(app(scope, receive, send))
    return int(sent[0]["status"])


def test_middleware_missing_host_header_returns_400(ledger: SqliteLedgerRepository) -> None:
    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock())
    app = create_app(reports, FixedClock(), "CHF", port=PORT)
    assert _raw_get(app, []) == 400


def test_middleware_duplicate_host_header_returns_400(ledger: SqliteLedgerRepository) -> None:
    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock())
    app = create_app(reports, FixedClock(), "CHF", port=PORT)
    both = [b"127.0.0.1:8000", b"evil.example"]
    assert _raw_get(app, both) == 400
    assert _raw_get(app, [b"127.0.0.1:8000"]) == 200


def test_middleware_port_80_also_accepts_bare_local_names(ledger: SqliteLedgerRepository) -> None:
    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", FixedClock())
    app = create_app(reports, FixedClock(), "CHF", port=80)
    assert _raw_get(app, [b"localhost"]) == 200
    assert _raw_get(app, [b"127.0.0.1"]) == 200
    other = create_app(reports, FixedClock(), "CHF", port=PORT)
    assert _raw_get(other, [b"localhost"]) == 400


@pytest.mark.parametrize("first_total", ["0", "-50"])
def test_series_endpoint_first_total_not_positive_returns_no_percent(
    tmp_path: Path, first_total: str
) -> None:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    seed(repo, 1, balances=[balance(ANN, date(2025, 3, 10), first_total)])
    seed(repo, 2, balances=[balance(ANN, date(2025, 3, 20), "100")])
    reports = ReportService(repo, LedgerFxRates(repo), "CHF", FixedClock())
    with TestClient(create_app(reports, FixedClock(), "CHF", port=PORT), base_url=LOCAL) as c:
        change = c.get("/api/v1/net-worth/series", params={"range": "1M"}).json()["change"]
    repo.close()
    assert Decimal(change["amount"]) == Decimal(100) - Decimal(first_total)
    assert change["percent"] is None and change["percent_display"] is None


def test_series_endpoint_sparse_monthly_data_anchors_change_at_range_start(
    tmp_path: Path,
) -> None:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    seed(repo, 1, balances=[balance(ANN, date(2025, 1, 15), "1000")])
    seed(repo, 2, balances=[balance(ANN, date(2025, 3, 15), "1100")])
    reports = ReportService(repo, LedgerFxRates(repo), "CHF", FixedClock())
    with TestClient(create_app(reports, FixedClock(), "CHF", port=PORT), base_url=LOCAL) as c:
        body = c.get("/api/v1/net-worth/series", params={"range": "1M"}).json()
        early = c.get("/api/v1/net-worth/series", params={"range": "All"}).json()
    repo.close()
    assert [(p["date"], p["range_start"]) for p in body["points"]] == [
        ("2025-02-28", True),
        ("2025-03-15", False),
    ]
    assert body["points"][0]["total_display"] == "1,000.00"
    assert body["change"]["amount_display"] == "+100.00"
    assert body["change"]["percent_display"] == "+10.00%"
    assert not any(p["range_start"] for p in early["points"])


def test_series_endpoint_no_data_before_range_start_adds_no_anchor(tmp_path: Path) -> None:
    repo = SqliteLedgerRepository(tmp_path / "data" / "famfin.db")
    seed(repo, 1, balances=[balance(ANN, date(2025, 3, 15), "1100")])
    reports = ReportService(repo, LedgerFxRates(repo), "CHF", FixedClock())
    with TestClient(create_app(reports, FixedClock(), "CHF", port=PORT), base_url=LOCAL) as c:
        body = c.get("/api/v1/net-worth/series", params={"range": "1M"}).json()
    repo.close()
    assert [p["date"] for p in body["points"]] == ["2025-03-15"]
    assert body["change"] is None
