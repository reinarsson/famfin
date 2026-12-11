from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import bp_samples
import pytest
from bp_samples import write
from ledger_helpers import ACCOUNT, batch
from sqlalchemy.exc import OperationalError
from typer.testing import CliRunner

from famfin.adapters import sqlite_schema as schema
from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.blueprints.canonical import to_canonical, to_json
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader
from famfin.blueprints.xml import XmlParser
from famfin.cli.main import app
from famfin.domain.model import FxQuote, FxRate
from famfin.ports import LedgerError

# Fictional data only; see docs/SPEC.md S3 and S5.
SENTINEL = "SENTINEL-77x"
runner = CliRunner()

BROKER_WITH_RATES_TOML = (
    bp_samples.BROKER_TOML.replace(
        'produces = ["positions", "balances"]', 'produces = ["positions", "balances", "rates"]'
    )
    + """
[rates]
container = "Statements/Statement"
records = "Rates/Rate"

[rates.fields]
as_of         = { attribute = "date", date_format = "%Y%m%d" }
from_currency = { attribute = "fromCurrency" }
to_currency   = { attribute = "toCurrency" }
rate          = { attribute = "rate" }
"""
)

RATES_XML_TOML = """
[blueprint]
id = "example-rates-xml"
version = 1
kind = "xml"
source = "example-broker"
produces = ["rates"]
status = "approved"

[detect]
root_element = "RateTable"

[account]
alias = "Broker A"

[rates]
container = "Table"
records = "Rate"

[rates.fields]
as_of         = { attribute = "date" }
from_currency = { attribute = "from" }
to_currency   = { attribute = "to" }
rate          = { attribute = "rate" }

[validate]
min_rows = 1
required_fields = ["rate"]
currencies = ["CHF"]
"""

RATES_CSV_TOML = """
[blueprint]
id = "example-rates-csv"
version = 1
kind = "delimited"
produces = ["rates"]

[detect]
header_contains = ["Day", "From", "To", "Rate"]

[account]
alias = "Main"

[rates.fields]
as_of         = { column = "Day" }
from_currency = { column = "From" }
to_currency   = { column = "To" }
rate          = { column = "Rate" }
"""


def rate_xml(*rows: str) -> str:
    body = "".join(
        f'<Rate date="{d}" from="{f}" to="{t}" rate="{r}"/>' for d, f, t, r in map(_row, rows)
    )
    return f"<RateTable><Table>{body}</Table></RateTable>"


def _row(text: str) -> tuple[str, str, str, str]:
    day, pair, value = text.split()
    return day, pair[:3], pair[3:], value


def load(bdir: Path, name: str, toml: str, bp_id: str):  # type: ignore[no-untyped-def]
    write(bdir, name, toml)
    return BlueprintLoader([bdir], strict=True).newest(bp_id)


# --- blueprint validation -------------------------------------------------------------------


def errors_for(bdir: Path, toml: str) -> str:
    write(bdir, "example-broker-xml@1.toml", toml)
    return "\n".join(BlueprintLoader([bdir], strict=False).errors)


def test_blueprint_loader_rates_container_elsewhere_is_valid(bdir: Path) -> None:
    toml = BROKER_WITH_RATES_TOML.replace(
        '[rates]\ncontainer = "Statements/Statement"', '[rates]\ncontainer = "Elsewhere"'
    )
    write(bdir, "example-broker-xml@1.toml", toml)
    blueprint = BlueprintLoader([bdir], strict=True).newest("example-broker-xml")
    assert [name for name, _ in blueprint.sections()] == ["positions", "balances", "rates"]
    assert blueprint.rates is not None and blueprint.section("rates") is blueprint.rates


def test_blueprint_loader_rates_missing_field_reports_error(bdir: Path) -> None:
    toml = BROKER_WITH_RATES_TOML.replace('rate          = { attribute = "rate" }\n', "")
    assert "[rates.fields] rate: required field is not mapped" in errors_for(bdir, toml)


def test_blueprint_loader_rates_container_and_produces_rules_report_errors(bdir: Path) -> None:
    no_container = BROKER_WITH_RATES_TOML.replace(
        'container = "Statements/Statement"\nrecords = "Rates/Rate"', 'records = "Rates/Rate"'
    )
    assert "[rates] container: required for kind xml" in errors_for(bdir, no_container)
    unlisted = BROKER_WITH_RATES_TOML.replace(
        'produces = ["positions", "balances", "rates"]', 'produces = ["positions", "balances"]'
    )
    assert "[rates] section: present but not listed in produces" in errors_for(bdir, unlisted)
    missing = BROKER_WITH_RATES_TOML.split("[rates]")[0]
    missing = missing.replace(
        'produces = ["positions", "balances"]', 'produces = ["positions", "balances", "rates"]'
    )
    assert "[rates] section: required because it is listed in produces" in errors_for(bdir, missing)


def test_blueprint_loader_rates_unknown_field_reports_error_and_other_sections_keep_container_rule(
    bdir: Path,
) -> None:
    toml = BROKER_WITH_RATES_TOML.replace(
        "[rates.fields]", "[rates.fields]\nbogus = { value = 'x' }"
    )
    assert "not a canonical field of rates" in errors_for(bdir, toml)
    # The container rule still binds the other sections.
    other = BROKER_WITH_RATES_TOML.replace(
        '[positions]\ncontainer = "Statements/Statement"', '[positions]\ncontainer = "Other"'
    )
    assert "[positions] container: must equal [account] container" in errors_for(bdir, other)


def test_blueprint_loader_required_fields_naming_rates_field_is_valid_and_unknown_is_error(
    bdir: Path,
) -> None:
    ok = RATES_XML_TOML.replace('required_fields = ["rate"]', 'required_fields = ["rate", "as_of"]')
    write(bdir, "example-rates-xml@1.toml", ok)
    assert BlueprintLoader([bdir], strict=True).newest("example-rates-xml")
    bad = RATES_XML_TOML.replace('["rate"]', '["bogus"]')
    write(bdir, "example-rates-xml@1.toml", bad)
    assert "'bogus' is not a canonical field" in "\n".join(
        BlueprintLoader([bdir], strict=False).errors
    )


def test_blueprint_loader_delimited_rates_with_container_reports_error(bdir: Path) -> None:
    toml = RATES_CSV_TOML.replace("[rates.fields]", '[rates]\ncontainer = "X"\n\n[rates.fields]')
    write(bdir, "example-rates-csv@1.toml", toml)
    errors = "\n".join(BlueprintLoader([bdir], strict=False).errors)
    assert "[rates] container: only valid for kind xml" in errors


# --- parsing -------------------------------------------------------------------------------


def test_xml_parse_rates_only_registers_no_account(bdir: Path, tmp_path: Path) -> None:
    blueprint = load(bdir, "example-rates-xml@1.toml", RATES_XML_TOML, "example-rates-xml")
    sample = write(tmp_path, "r.xml", rate_xml("20240329 eurchf 0.9412", "20240329 usdchf 0.88"))
    result = XmlParser().parse(sample, blueprint)
    assert result.account_identifiers == {} and result.account_aliases == {}
    assert result.rates == [
        FxRate(date(2024, 3, 29), "EUR", "CHF", Decimal("0.9412"), ""),
        FxRate(date(2024, 3, 29), "USD", "CHF", Decimal("0.88"), ""),
    ]


def test_xml_parse_rates_beside_positions_reads_statement_container(
    bdir: Path, tmp_path: Path
) -> None:
    blueprint = load(
        bdir, "example-broker-xml@1.toml", BROKER_WITH_RATES_TOML, "example-broker-xml"
    )
    xml = bp_samples.BROKER_XML.replace(
        "</Positions>",
        '</Positions><Rates><Rate date="20240329" fromCurrency="eur" toCurrency="chf"'
        ' rate="0.9412"/></Rates>',
        1,
    )
    result = XmlParser().parse(write(tmp_path, "b.xml", xml), blueprint)
    assert [(r.from_currency, r.to_currency) for r in result.rates] == [("EUR", "CHF")]
    assert sorted(result.account_identifiers.values()) == ["U1234567", "U7654321"]


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ("20240329 EURO CHF 0.9", "record 1: field from_currency: not a 3-letter"),
        ("20240329 EUR C1F 0.9", "field to_currency: not a 3-letter"),
        ("20240329 EUR \u0131\u0131\u0131 0.9", "field to_currency: not a 3-letter"),
        ("20240329 EUR EUR 1", "field to_currency: must differ from from_currency"),
        ("20240329 EUR CHF 0", "field rate: must be greater than 0"),
        ("20240329 EUR CHF -0.5", "field rate: must be greater than 0"),
        ("20240329 EUR CHF abc", "field rate: not a valid number"),
        ("20240329 EUR CHF ", "field rate: value is empty"),
        ("not-a-date EUR CHF 1", "field as_of: not a valid date"),
    ],
)
def test_xml_parse_invalid_rate_row_raises_error_without_values(
    bdir: Path, tmp_path: Path, row: str, expected: str
) -> None:
    blueprint = load(bdir, "example-rates-xml@1.toml", RATES_XML_TOML, "example-rates-xml")
    day, from_cur, to_cur, value = row.split(" ")
    xml = (
        "<RateTable><Table>"
        f'<Rate date="{day}" from="{from_cur}" to="{to_cur}" rate="{value}"/>'
        "</Table></RateTable>"
    )
    if day == "not-a-date":
        xml = xml.replace(day, "20240399")
        expected = "field as_of: not a valid date"
    with pytest.raises(ValueError, match="example-rates-xml@1") as caught:
        XmlParser().parse(write(tmp_path, "r.xml", xml), blueprint)
    message = str(caught.value)
    assert expected in message
    for leaked in (from_cur, to_cur, value.strip(), "20240399"):
        if leaked:
            assert f"={leaked}" not in message and f"'{leaked}'" not in message


def test_xml_parse_missing_rate_or_no_rows_raises_error(bdir: Path, tmp_path: Path) -> None:
    blueprint = load(bdir, "example-rates-xml@1.toml", RATES_XML_TOML, "example-rates-xml")
    missing = '<RateTable><Table><Rate date="20240329" from="EUR" to="CHF"/></Table></RateTable>'
    with pytest.raises(ValueError, match="field rate: value is not present"):
        XmlParser().parse(write(tmp_path, "m.xml", missing), blueprint)
    with pytest.raises(ValueError, match="expected at least 1 record"):
        XmlParser().parse(write(tmp_path, "e.xml", "<RateTable><Table/></RateTable>"), blueprint)


def test_validate_result_currencies_list_ignores_rates_and_accepts_file(
    bdir: Path, tmp_path: Path
) -> None:
    # `currencies` restricts money, not the quote currencies of a rate (USD is not in the list).
    blueprint = load(bdir, "example-rates-xml@1.toml", RATES_XML_TOML, "example-rates-xml")
    sample = write(tmp_path, "r.xml", rate_xml("20240329 usdeur 0.9"))
    assert len(XmlParser().parse(sample, blueprint).rates) == 1


def test_delimited_parse_rates_uppercases_and_sorts_canonical(bdir: Path, tmp_path: Path) -> None:
    blueprint = load(bdir, "example-rates-csv@1.toml", RATES_CSV_TOML, "example-rates-csv")
    text = "Day,From,To,Rate\n2024-03-29,usd,chf,0.88\n2024-03-28,eur,chf,0.9412\n"
    result = DelimitedParser().parse(write(tmp_path, "r.csv", text), blueprint)
    assert result.account_identifiers == {} and result.account_aliases == {}
    assert to_canonical(result)["rates"] == [
        {"as_of": "2024-03-28", "from_currency": "EUR", "to_currency": "CHF", "rate": "0.9412"},
        {"as_of": "2024-03-29", "from_currency": "USD", "to_currency": "CHF", "rate": "0.88"},
    ]
    bad = "Day,From,To,Rate\n2024-03-29,usd,chf,-1\n"
    with pytest.raises(ValueError, match=r"\[rates\] row 2: field rate: must be greater than 0"):
        DelimitedParser().parse(write(tmp_path, "b.csv", bad), blueprint)


def test_to_json_rates_key_present_only_when_rates_exist(
    bank_bp: Path, bdir: Path, tmp_path: Path
) -> None:
    bank = BlueprintLoader([bdir]).newest("example-bank-csv")
    sample = write(tmp_path, "bank.csv", bp_samples.BANK_CSV, "latin-1")
    plain = json.loads(to_json(DelimitedParser().parse(sample, bank)))
    assert list(plain) == ["accounts", "transactions", "balances", "positions", "warnings"]
    blueprint = load(bdir, "example-rates-xml@1.toml", RATES_XML_TOML, "example-rates-xml")
    with_rates = XmlParser().parse(
        write(tmp_path, "r.xml", rate_xml("20240329 eurchf 0.90")), blueprint
    )
    assert list(json.loads(to_json(with_rates))) == [
        "accounts",
        "transactions",
        "balances",
        "positions",
        "rates",
        "warnings",
    ]
    assert json.loads(to_json(with_rates))["rates"][0]["rate"] == "0.90"


# --- ledger ---------------------------------------------------------------------------------


def fx(day: date, from_cur: str, to_cur: str, rate: str, batch_id: str = "b1") -> FxRate:
    return FxRate(day, from_cur, to_cur, Decimal(rate), batch_id)


def test_save_batch_rates_reimport_upserts_rate(repo: SqliteLedgerRepository, db: Path) -> None:
    day = date(2025, 1, 31)
    repo.save_batch(
        batch(1), [], [], [], [ACCOUNT], rates=[fx(day, "EUR", "CHF", "0.94120000000001")]
    )
    stored = repo.latest_rate("EUR", "CHF", day)
    assert stored == fx(day, "EUR", "CHF", "0.94120000000001")
    assert repo.latest_rate("CHF", "EUR", day) is None
    repo.save_batch(
        batch(2, sha="c" * 64),
        [],
        [],
        [],
        [ACCOUNT],
        rates=[fx(day, "EUR", "CHF", "0.95", "b2")],
    )
    assert repo.latest_rate("EUR", "CHF", day) == fx(day, "EUR", "CHF", "0.95", "b2")
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM fx_rates").fetchone()[0] == 1
        assert conn.execute("SELECT rate FROM fx_rates").fetchone()[0] == "0.95"


def test_latest_rate_date_bound_returns_newest_on_or_before(repo: SqliteLedgerRepository) -> None:
    rates = [fx(date(2025, 1, d), "EUR", "CHF", f"0.{d}") for d in (10, 20, 30)]
    repo.save_batch(batch(1), [], [], [], [ACCOUNT], rates=rates)
    assert repo.latest_rate("EUR", "CHF", date(2025, 1, 25)) == rates[1]
    assert repo.latest_rate("EUR", "CHF", date(2025, 1, 20)) == rates[1]
    assert repo.latest_rate("EUR", "CHF", date(2025, 1, 9)) is None


def test_save_batch_rate_without_batch_raises_ledger_error_and_rolls_back(
    repo: SqliteLedgerRepository,
) -> None:
    orphan = fx(date(2025, 1, 31), "EUR", "CHF", "0.9", "missing")
    with pytest.raises(LedgerError):
        repo.save_batch(batch(1), [], [], [], [ACCOUNT], rates=[orphan])
    assert repo.list_batches() == []


def make_version_one(db: Path) -> None:
    SqliteLedgerRepository(db).close()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE fx_rates")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()


def test_open_version_one_database_upgrades_to_two(db: Path) -> None:
    make_version_one(db)
    repo = SqliteLedgerRepository(db)
    day = date(2025, 1, 31)
    repo.save_batch(batch(1), [], [], [], [ACCOUNT], rates=[fx(day, "EUR", "CHF", "0.9")])
    assert repo.latest_rate("EUR", "CHF", day) is not None
    repo.close()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "fx_rates" in names
    SqliteLedgerRepository(db).close()  # reopening a version-2 database changes nothing


def test_open_failed_upgrade_leaves_version_one(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_version_one(db)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("boom", None, Exception("boom"))

    monkeypatch.setattr(schema.fx_rates, "create", fail)
    with pytest.raises(LedgerError):
        SqliteLedgerRepository(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1


def test_open_version_three_raises_newer_error(db: Path) -> None:
    SqliteLedgerRepository(db).close()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    with pytest.raises(RuntimeError, match="newer"):
        SqliteLedgerRepository(db)


# --- LedgerFxRates --------------------------------------------------------------------------


@pytest.fixture
def fx_rates(repo: SqliteLedgerRepository) -> LedgerFxRates:
    return LedgerFxRates(repo)


def store(repo: SqliteLedgerRepository, *rates: FxRate) -> None:
    number = len(repo.list_batches()) + 1
    stamped = [replace(r, batch_id=f"b{number}") for r in rates]
    repo.save_batch(batch(number, sha=f"{number:064d}"), [], [], [], [ACCOUNT], rates=stamped)


def test_rate_same_currency_returns_exact_one(fx_rates: LedgerFxRates) -> None:
    quote = fx_rates.rate("CHF", "CHF", date(2025, 2, 3))
    assert quote == FxQuote(Decimal(1), date(2025, 2, 3))


def test_rate_missing_or_out_of_range_returns_none(
    fx_rates: LedgerFxRates, repo: SqliteLedgerRepository
) -> None:
    assert fx_rates.rate("EUR", "CHF", date(2025, 2, 3)) is None
    store(repo, fx(date(2025, 2, 4), "EUR", "CHF", "0.9"))  # after the date
    assert fx_rates.rate("EUR", "CHF", date(2025, 2, 3)) is None
    store(repo, fx(date(2025, 1, 1), "USD", "CHF", "0.9"))  # no cross rates
    assert fx_rates.rate("USD", "EUR", date(2025, 2, 3)) is None


def test_rate_direct_returns_rate_with_its_own_date(
    fx_rates: LedgerFxRates, repo: SqliteLedgerRepository
) -> None:
    store(repo, fx(date(2025, 1, 30), "EUR", "CHF", "0.94"))
    assert fx_rates.rate("EUR", "CHF", date(2025, 2, 3)) == FxQuote(
        Decimal("0.94"), date(2025, 1, 30)
    )


def test_rate_inverse_terminating_returns_exact_value(
    fx_rates: LedgerFxRates, repo: SqliteLedgerRepository
) -> None:
    store(repo, fx(date(2025, 1, 30), "EUR", "CHF", "0.5"))
    assert fx_rates.rate("CHF", "EUR", date(2025, 2, 3)) == FxQuote(Decimal(2), date(2025, 1, 30))


def test_rate_direct_and_inverse_newer_wins_and_direct_wins_tie(
    fx_rates: LedgerFxRates, repo: SqliteLedgerRepository
) -> None:
    store(
        repo,
        fx(date(2025, 1, 10), "EUR", "CHF", "0.9"),
        fx(date(2025, 1, 20), "CHF", "EUR", "1.25"),
    )
    newer = fx_rates.rate("EUR", "CHF", date(2025, 2, 3))
    assert newer == FxQuote(Decimal("0.8"), date(2025, 1, 20))
    store(repo, fx(date(2025, 1, 20), "EUR", "CHF", "0.91"))
    tie = fx_rates.rate("EUR", "CHF", date(2025, 2, 3))
    assert tie == FxQuote(Decimal("0.91"), date(2025, 1, 20))


# --- import pipeline ------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "home"
    bdir = tmp_path / "blueprints"
    bdir.mkdir()
    write(bdir, "example-rates-xml@1.toml", RATES_XML_TOML.replace('currencies = ["CHF"]\n', ""))
    write(bdir, "example-broker-xml@1.toml", BROKER_WITH_RATES_TOML)
    for name in ("config", "inbox", "archive", "data"):
        (root / name).mkdir(parents=True)
    config = root / "config"
    (config / "famfin.toml").write_text(
        f'schema_version = 1\nbase_currency = "CHF"\nblueprint_dirs = ["{bdir.as_posix()}"]\n'
        '\n[household]\nmembers = ["ann"]\n',
        encoding="utf-8",
    )
    (config / "investments.toml").write_text(
        '[example-broker]\nname = "Example Broker"\ncountry = "US"\n'
        'blueprints = ["example-broker-xml", "example-rates-xml"]\n\n'
        '[[example-broker.accounts]]\nalias = "Broker A"\nowner = "ann"\ncurrency = "USD"\n'
        'match = "567"\n\n[[example-broker.accounts]]\nalias = "Broker B"\nowner = "ann"\n'
        'currency = "CHF"\nmatch = "321"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("FAMFIN_HOME", str(root))
    return root


def run(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, list(args))
    return result.exit_code, result.output


def stored_rates(home: Path) -> list[tuple[str, str, str, str]]:
    with closing(sqlite3.connect(home / "data" / "famfin.db")) as conn:
        return list(
            conn.execute(
                "SELECT as_of, from_currency, to_currency, rate FROM fx_rates ORDER BY 1, 2, 3"
            )
        )


def test_import_rates_only_file_collapses_identical_duplicates(home: Path) -> None:
    table = rate_xml("20240329 eurchf 0.9412", "20240329 eurchf 0.94120", "20250105 usdchf 0.88")
    write(home / "inbox", "rates.xml", table)
    code, out = run("import")
    assert code == 0, out
    assert "rates=2" in out
    assert stored_rates(home) == [
        ("2024-03-29", "EUR", "CHF", "0.9412"),
        ("2025-01-05", "USD", "CHF", "0.88"),
    ]
    assert (home / "archive" / "example-broker" / "2025" / "rates.xml").is_file()
    code, out = run("batches", "list")
    assert code == 0 and "rates=2" in out


def test_import_conflicting_rates_fails_file_without_rate(home: Path) -> None:
    write(home / "inbox", "rates.xml", rate_xml("20240329 eurchf 0.9412", "20240329 eurchf 0.8765"))
    code, out = run("import")
    assert code == 1
    assert "failed rates.xml: conflicting rates for EUR/CHF as of 2024-03-29" in out
    assert "0.9412" not in out and "0.8765" not in out
    assert (home / "inbox" / "rates.xml").is_file()
    assert not (home / "data" / "famfin.db").exists() or stored_rates(home) == []


def test_import_changed_rate_file_upserts_stored_rate(home: Path) -> None:
    write(home / "inbox", "a.xml", rate_xml("20240329 eurchf 0.9412"))
    assert run("import")[0] == 0
    write(home / "inbox", "b.xml", rate_xml("20240329 eurchf 0.9500"))
    assert run("import")[0] == 0
    assert stored_rates(home) == [("2024-03-29", "EUR", "CHF", "0.9500")]


def test_import_broker_file_with_rates_stores_positions_and_rates(home: Path) -> None:
    xml = bp_samples.BROKER_XML.replace(
        "</Positions>",
        '</Positions><Rates><Rate date="20240329" fromCurrency="USD" toCurrency="CHF"'
        ' rate="0.88"/></Rates>',
    )
    write(home / "inbox", "report.xml", xml)
    code, out = run("import")
    assert code == 0, out
    # Both statements repeat the rate table: identical duplicates collapse to one.
    assert "positions=3" in out and "rates=1" in out
    assert stored_rates(home) == [("2024-03-29", "USD", "CHF", "0.88")]
    assert "U1234567" not in out


def test_xml_parse_rates_do_not_satisfy_min_rows_of_main_records(
    bdir: Path, tmp_path: Path
) -> None:
    blueprint = load(
        bdir, "example-broker-xml@1.toml", BROKER_WITH_RATES_TOML, "example-broker-xml"
    )
    xml = (
        '<Report><Statements><Statement accountId="U1234567" toDate="20240329">'
        '<Rates><Rate date="20240329" fromCurrency="EUR" toCurrency="CHF" rate="0.9"/></Rates>'
        "</Statement></Statements></Report>"
    )
    with pytest.raises(ValueError, match="expected at least 1 record"):
        XmlParser().parse(write(tmp_path, "b.xml", xml), blueprint)


def test_rate_inverse_non_terminating_is_rounded_to_28_digits(
    fx_rates: LedgerFxRates, repo: SqliteLedgerRepository
) -> None:
    store(repo, fx(date(2025, 1, 30), "CHF", "EUR", "3"))
    quote = fx_rates.rate("EUR", "CHF", date(2025, 2, 3))
    assert quote == FxQuote(Decimal("0.3333333333333333333333333333"), date(2025, 1, 30))
    assert quote is not None and len(quote.rate.as_tuple().digits) == 28


def test_latest_rate_database_error_raises_ledger_error(
    repo: SqliteLedgerRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("boom", None, Exception("boom"))

    monkeypatch.setattr(repo._engine, "connect", fail)
    with pytest.raises(LedgerError, match="reading rates"):
        repo.latest_rate("EUR", "CHF", date(2025, 1, 1))


def add_source_listing(home: Path, blueprint_id: str) -> None:
    with (home / "config" / "banks.toml").open("a", encoding="utf-8") as handle:
        handle.write(
            f'[other-bank]\nname = "Other Bank"\ncountry = "CH"\nblueprints = ["{blueprint_id}"]\n'
        )


def undeclared_rates_blueprint(home: Path, blueprint_id: str) -> None:
    bdir = home.parent / "blueprints"
    toml = RATES_XML_TOML.replace('source = "example-broker"\n', "").replace(
        "example-rates-xml", blueprint_id
    )
    write(bdir, f"{blueprint_id}@1.toml", toml.replace('currencies = ["CHF"]\n', ""))
    investments = home / "config" / "investments.toml"
    text = investments.read_text(encoding="utf-8")
    investments.write_text(
        text.replace('"example-rates-xml"]', f'"example-rates-xml", "{blueprint_id}"]'),
        encoding="utf-8",
    )


def test_import_rates_only_without_declared_source_uses_single_candidate(home: Path) -> None:
    undeclared_rates_blueprint(home, "example-rates-open")
    write(
        home / "inbox",
        "rates.xml",
        rate_xml("20240329 eurchf 0.9412"),
    )
    code, out = run(
        "import", "--blueprint", "example-rates-open@1", str(home / "inbox" / "rates.xml")
    )
    assert code == 0, out
    assert (home / "archive" / "example-broker" / "2024" / "rates.xml").is_file()


def test_import_rates_only_with_several_candidates_and_no_source_fails(home: Path) -> None:
    undeclared_rates_blueprint(home, "example-rates-open")
    add_source_listing(home, "example-rates-open")
    path = write(home / "inbox", "rates.xml", rate_xml("20240329 eurchf 0.9412"))
    code, out = run("import", "--blueprint", "example-rates-open@1", str(path))
    assert code == 1
    assert "no account in the file and several sources list this blueprint" in out
    assert path.is_file() and stored_rates(home) == []


def test_import_rates_only_with_declared_source_among_candidates_uses_it(home: Path) -> None:
    add_source_listing(home, "example-rates-xml")
    write(home / "inbox", "rates.xml", rate_xml("20240329 eurchf 0.9412"))
    code, out = run("import")
    assert code == 0, out
    assert (home / "archive" / "example-broker" / "2024" / "rates.xml").is_file()
