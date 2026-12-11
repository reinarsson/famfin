from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

import bp_samples
import pytest
from bp_samples import write
from typer.testing import CliRunner

from famfin.adapters.clock import SystemClock
from famfin.adapters.config_accounts import ConfigAccountResolver
from famfin.adapters.filestore import FilesystemStore
from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.app.registry import ParserRegistry
from famfin.app.reports import ReportService
from famfin.blueprints.canonical import to_json
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader
from famfin.blueprints.model import Blueprint
from famfin.blueprints.xml import XmlParser
from famfin.cli.main import app
from famfin.config.loader import FamfinConfig
from famfin.domain.fingerprint import fingerprint, normalize_description
from famfin.domain.masking import mask_file_name
from famfin.domain.money import Money
from famfin.ports import ParseResult

# Fictional data only; see docs/SPEC.md S3 and S5.
runner = CliRunner()

FAMFIN_TOML = """\
schema_version = 1
base_currency = "CHF"
blueprint_dirs = ["BDIR"]

[household]
members = ["ann"]
"""

BANKS_TOML = """\
[example-bank]
name = "Example Bank"
country = "CH"
blueprints = ["example-bank-csv"]

[[example-bank.accounts]]
alias = "Main"
owner = "ann"
currency = "CHF"
match = "0123"
"""

INVEST_TOML = """\
[example-broker]
name = "Example Broker"
country = "US"
blueprints = ["example-broker-xml"]

[[example-broker.accounts]]
alias = "Broker A"
owner = "ann"
currency = "USD"
match = "567"

[[example-broker.accounts]]
alias = "Broker B"
owner = "ann"
currency = "CHF"
match = "321"
"""

HEADER = "Date;Text;Debit;Credit;Balance;Reference;Value date;Account\n"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "home"
    bdir = tmp_path / "blueprints"
    bdir.mkdir()
    write(bdir, "example-bank-csv@1.toml", bp_samples.BANK_TOML)
    write(bdir, "example-broker-xml@1.toml", bp_samples.BROKER_TOML)
    for name in ("config", "inbox", "archive", "data"):
        (root / name).mkdir(parents=True)
    config = root / "config"
    (config / "famfin.toml").write_text(
        FAMFIN_TOML.replace("BDIR", bdir.as_posix()), encoding="utf-8"
    )
    (config / "banks.toml").write_text(BANKS_TOML, encoding="utf-8")
    (config / "investments.toml").write_text(INVEST_TOML, encoding="utf-8")
    monkeypatch.setenv("FAMFIN_HOME", str(root))
    return root


def run(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, list(args))
    return result.exit_code, result.output


def repo(home: Path) -> SqliteLedgerRepository:
    return SqliteLedgerRepository(home / "data" / "famfin.db")


def fingerprints(home: Path) -> set[str]:
    with closing(sqlite3.connect(home / "data" / "famfin.db")) as conn:
        return {r[0] for r in conn.execute("SELECT fingerprint FROM transactions")}


def test_broker_import_then_show_positions(home: Path) -> None:
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out
    assert "imported report.xml" in out
    assert "positions=3" in out and "balances=2" in out
    assert not (home / "inbox" / "report.xml").exists()
    assert (home / "archive" / "example-broker" / "2024" / "report.xml").is_file()
    assert "U1234567" not in out

    code, out = run("show", "positions")
    assert code == 0, out
    assert "Broker A" in out and "Broker B" in out
    assert "ABC" in out and "BND" in out and "XYZ" in out
    assert "125.0" in out and "2024-03-29" in out

    code, out = run("show", "positions", "--account", "Broker B")
    assert "XYZ" in out and "ABC" not in out
    code, out = run("show", "positions", "--date", "2024-03-29")
    assert "ABC" in out
    code, out = run("show", "positions", "--account", "Nope")
    assert code == 1
    code, out = run("show", "positions", "--date", "29.03.2024")
    assert code == 1


def test_show_positions_empty(home: Path) -> None:
    code, out = run("show", "positions")
    assert code == 0 and "No positions found" in out


def test_reimport_same_file_is_noop_and_file_stays(home: Path) -> None:
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    assert run("import")[0] == 0
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0
    assert "already imported report.xml" in out
    assert len(repo(home).list_batches()) == 1
    assert (home / "inbox" / "report.xml").is_file()
    assert len(list((home / "archive").rglob("*.xml"))) == 1


def test_unmatched_file_stays_with_reason(home: Path) -> None:
    write(home / "inbox", "notes.txt", "hello")
    code, out = run("import")
    assert code == 1
    assert "failed notes.txt: no blueprint matches this file" in out
    assert (home / "inbox" / "notes.txt").is_file()
    assert repo(home).list_batches() == []


def test_failure_does_not_stop_other_files(home: Path) -> None:
    write(home / "inbox", "a-notes.txt", "hello")
    write(home / "inbox", "b-report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 1
    assert "failed a-notes.txt" in out and "imported b-report.xml" in out
    assert (home / "inbox" / "a-notes.txt").is_file()


def test_unresolved_account_fails_masked(home: Path) -> None:
    (home / "config" / "banks.toml").write_text(
        BANKS_TOML.replace('"0123"', '"9999"'), encoding="utf-8"
    )
    write(
        home / "inbox", "bank.csv", HEADER + "01.03.2024;Kiosk;4.50;;95.50;;;FAKE-0123\n", "latin-1"
    )
    code, out = run("import")
    assert code == 1
    assert "account ****123 matches no single configured account" in out
    assert "FAKE-0123" not in out
    assert (home / "inbox" / "bank.csv").is_file()
    assert repo(home).list_batches() == []


def test_ambiguous_account_is_unresolved(home: Path) -> None:
    both = BANKS_TOML + (
        '\n[[example-bank.accounts]]\nalias = "Second"\nowner = "ann"\n'
        'currency = "CHF"\nmatch = "123"\n'
    )
    (home / "config" / "banks.toml").write_text(both, encoding="utf-8")
    resolver = ConfigAccountResolver(FamfinConfig(home))
    src = ["example-bank"]
    assert resolver.resolve(src, "FAKE-0123") is None
    assert resolver.resolve(src, "FAKE-9123") is not None
    assert resolver.resolve(src, "zzz") is None
    assert resolver.resolve_alias(src, "Main") is not None
    assert resolver.resolve_alias(src, "Missing") is None


def test_forced_blueprint(home: Path) -> None:
    path = write(home / "inbox", "export.dat", bp_samples.BROKER_XML)
    code, out = run("import", str(path))
    assert code == 1 and "no blueprint matches" in out
    code, out = run("import", str(path), "--blueprint", "example-broker-xml@1")
    assert code == 0, out
    assert "imported export.dat" in out
    path = write(home / "inbox", "export.dat", bp_samples.BROKER_XML)
    code, out = run("import", str(path), "--blueprint", "nope@1")
    assert code == 1 and "nope@1 not found" in out
    code, out = run("import", str(path), "--blueprint", "bad")
    assert code == 1 and "<id>@<version>" in out
    code, out = run("import", str(home / "inbox" / "missing.xml"))
    assert code == 1 and "does not exist" in out


def test_forced_blueprint_that_cannot_parse_the_file(home: Path) -> None:
    path = write(home / "inbox", "junk.xml", "<Other/>")
    code, out = run("import", str(path), "--blueprint", "example-broker-xml@1")
    assert code == 1 and "failed junk.xml" in out
    assert path.is_file()


def test_bank_import_and_overlapping_export_dedupes(home: Path) -> None:
    write(home / "inbox", "one.csv", bp_samples.BANK_CSV, "latin-1")
    code, out = run("import")
    assert code == 0, out
    assert "transactions=3" in out and "balances=2" in out
    second = (
        HEADER + "01.03.2024;Kiosk;4.50;;1'950.00;;;FAKE-0123\n"
        "04.03.2024;Salary;;3'000.00;4'950.00;R2;04.03.2024;FAKE-0123\n"
        "05.03.2024;Bakery;50.00;;4'900.00;;;FAKE-0123\n"
    )
    write(home / "inbox", "two.csv", second, "latin-1")
    code, out = run("import")
    assert code == 0, out
    assert "transactions=1" in out
    assert "2 duplicate transaction(s) skipped" in out
    newest = repo(home).list_batches()[0]
    assert newest.counts["transactions"] == 1
    assert newest.warnings == ("2 duplicate transaction(s) skipped",)
    assert len(fingerprints(home)) == 4
    assert (home / "archive" / "example-bank" / "2024" / "two.csv").is_file()


def test_same_day_duplicates_are_both_kept(home: Path) -> None:
    csv_text = (
        HEADER + "01.03.2024;Coffee;3.00;;997.00;;;FAKE-0123\n"
        "01.03.2024;Coffee;3.00;;994.00;;;FAKE-0123\n"
    )
    write(home / "inbox", "dup.csv", csv_text, "latin-1")
    code, out = run("import")
    assert code == 0, out
    assert "transactions=2" in out
    assert len(fingerprints(home)) == 2


def test_archive_year_is_latest_record_year(home: Path) -> None:
    xml = bp_samples.BROKER_XML.replace("20240329", "20231231")
    write(home / "inbox", "old.xml", xml)
    assert run("import")[0] == 0
    assert (home / "archive" / "example-broker" / "2023" / "old.xml").is_file()


def test_file_name_is_masked_in_batch(home: Path) -> None:
    write(home / "inbox", "statement_12345678.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0
    assert "statement_****678.xml" in out and "12345678" not in out
    assert repo(home).list_batches()[0].file_name == "statement_****678.xml"
    assert "12345678" not in run("batches", "list")[1]


def test_mask_file_name() -> None:
    assert mask_file_name("statement_12345678.xml") == "statement_****678.xml"
    assert mask_file_name("a1234b.csv") == "a1234b.csv"
    assert mask_file_name("12345-9876543.csv") == "****345-****543.csv"


def test_fingerprint_is_stable_and_normalized() -> None:
    d = date(2024, 3, 1)
    a = fingerprint("acc", d, Money(Decimal("45.50"), "CHF"), "  Kiosk   Müller ")
    b = fingerprint("acc", d, Money(Decimal("45.5"), "CHF"), "kiosk müller")
    assert a == b and len(a) == 64
    assert a != fingerprint("acc", d, Money(Decimal("45.5"), "CHF"), "kiosk müller", 1)
    assert a != fingerprint("acc", d, Money(Decimal("45.5"), "EUR"), "kiosk müller")
    assert normalize_description(" A \t B ") == "a b"


def test_registry_selects_parser_by_kind(bdir: Path, bank_bp: Path) -> None:
    bp = BlueprintLoader([bdir]).newest("example-bank-csv")
    assert isinstance(ParserRegistry([DelimitedParser(), XmlParser()]).get(bp), DelimitedParser)


def test_registry_raises_without_parser(bdir: Path, bank_bp: Path) -> None:
    bp = BlueprintLoader([bdir]).newest("example-bank-csv")
    with pytest.raises(KeyError):
        ParserRegistry([XmlParser()]).get(bp)


def test_deduplicator_stamps_ids(home: Path) -> None:
    write(home / "inbox", "one.csv", bp_samples.BANK_CSV, "latin-1")
    assert run("import")[0] == 0
    fps = fingerprints(home)
    assert len(fps) == 3 and all(len(f) == 64 for f in fps)


def test_report_service_alias_lookup(home: Path) -> None:
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    assert run("import")[0] == 0
    ledger = repo(home)
    reports = ReportService(ledger, LedgerFxRates(ledger), "CHF", SystemClock())
    assert len(reports.positions(account_alias="Broker A")) == 2
    assert len(reports.positions()) == 3
    with pytest.raises(ValueError, match="no account with alias"):
        reports.positions(account_alias="x")


def test_show_positions_bare_home_without_config_reports_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "bare"))
    code, out = run("show", "positions")
    assert code == 0, out
    assert "No positions found." in out


@pytest.fixture
def approve_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "emptyhome"))
    bdir = tmp_path / "blueprints"
    bdir.mkdir()
    toml = bp_samples.BANK_TOML.replace('status = "approved"', 'status = "draft"')
    write(bdir, "example-bank-csv@1.toml", toml)
    sample_dir = tmp_path / "fixtures" / "example-bank-csv" / "1"
    sample_dir.mkdir(parents=True)
    write(sample_dir, "sample.csv", bp_samples.BANK_CSV, "latin-1")
    return bdir, sample_dir


def test_approve_writes_expected_and_flips_status(approve_setup: tuple[Path, Path]) -> None:
    bdir, sample_dir = approve_setup
    code, out = run("blueprints", "approve", "example-bank-csv", "--dir", str(bdir))
    assert code == 0, out
    assert "private repository" in out
    toml = (bdir / "example-bank-csv@1.toml").read_text(encoding="utf-8")
    assert 'status = "approved"' in toml and '"draft"' not in toml
    bp = BlueprintLoader([bdir]).newest("example-bank-csv")
    expected = json.loads((sample_dir / "expected.json").read_text(encoding="utf-8"))
    parsed = DelimitedParser().parse(sample_dir / "sample.csv", bp)
    assert expected == json.loads(to_json(parsed))
    assert bp.status == "approved"
    assert expected["accounts"] == [{"key": "acct-1", "identifier": "****123"}]
    salary = next(t for t in expected["transactions"] if t["description"] == "Salary")
    assert salary["amount"] == "3000.00" and salary["booking_date"] == "2024-03-04"
    assert salary["currency"] == "CHF"
    code, out = run("blueprints", "approve", "example-bank-csv", "--dir", str(bdir))
    assert code == 1 and "already approved" in out


def test_approve_refuses_when_expected_exists(approve_setup: tuple[Path, Path]) -> None:
    bdir, sample_dir = approve_setup
    (sample_dir / "expected.json").write_text("{}", encoding="utf-8")
    code, out = run("blueprints", "approve", "example-bank-csv", "--dir", str(bdir))
    assert code == 1 and "already exists" in out
    assert 'status = "draft"' in (bdir / "example-bank-csv@1.toml").read_text(encoding="utf-8")


def test_approve_without_sample_or_with_bad_sample(approve_setup: tuple[Path, Path]) -> None:
    bdir, sample_dir = approve_setup
    write(sample_dir, "sample.csv", HEADER, "latin-1")
    code, out = run("blueprints", "approve", "example-bank-csv", "--dir", str(bdir))
    assert code == 1
    assert not (sample_dir / "expected.json").exists()
    assert 'status = "draft"' in (bdir / "example-bank-csv@1.toml").read_text(encoding="utf-8")
    code, out = run(
        "blueprints", "approve", "example-bank-csv", "--dir", str(bdir), "--fixtures", str(bdir)
    )
    assert code == 1 and "No sample found" in out


def test_approve_rolls_back_expected_when_status_flip_fails(
    approve_setup: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    bdir, sample_dir = approve_setup
    real_replace = os.replace
    calls: list[str] = []

    def flaky(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        calls.append(str(dst))
        if str(dst).endswith(".toml"):
            raise OSError("disk full")
        real_replace(src, dst)

    monkeypatch.setattr("famfin.app.approval.os.replace", flaky)
    code, out = run("blueprints", "approve", "example-bank-csv", "--dir", str(bdir))
    assert code == 1 and "nothing was approved" in out
    assert calls[0].endswith("expected.json")
    assert not (sample_dir / "expected.json").exists()
    assert sorted(p.name for p in sample_dir.iterdir()) == ["sample.csv"]
    assert sorted(p.name for p in bdir.iterdir()) == ["example-bank-csv@1.toml"]
    assert 'status = "draft"' in (bdir / "example-bank-csv@1.toml").read_text(encoding="utf-8")


def test_approve_refuses_more_than_one_sample(approve_setup: tuple[Path, Path]) -> None:
    bdir, sample_dir = approve_setup
    write(sample_dir, "sample.txt", "x")
    code, out = run("blueprints", "approve", "example-bank-csv", "--dir", str(bdir))
    assert code == 1 and "More than one sample" in out
    assert not (sample_dir / "expected.json").exists()


def test_archive_failure_after_save_is_imported_with_warning(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: FilesystemStore, path: Path, source_id: str, year: int) -> Path:
        raise OSError("locked")

    monkeypatch.setattr(FilesystemStore, "archive", broken)
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out
    assert "imported report.xml" in out and "could not be moved to the archive" in out
    assert len(repo(home).list_batches()) == 1
    assert (home / "inbox" / "report.xml").is_file()


def test_forced_blueprint_applies_to_whole_inbox(home: Path) -> None:
    write(home / "inbox", "a.dat", bp_samples.BROKER_XML)
    write(home / "inbox", "b.dat", bp_samples.BROKER_XML.replace("20240329", "20240330"))
    code, out = run("import", "--blueprint", "example-broker-xml@1")
    assert code == 0, out
    assert "imported a.dat" in out and "imported b.dat" in out


def test_source_comes_from_config_listing_the_blueprint(home: Path) -> None:
    renamed = INVEST_TOML.replace("[example-broker", "[renamed-broker")
    (home / "config" / "investments.toml").write_text(renamed, encoding="utf-8")
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out
    assert (home / "archive" / "renamed-broker" / "2024" / "report.xml").is_file()


def test_declared_source_is_preferred_among_candidates(home: Path) -> None:
    other = (
        INVEST_TOML.replace("[example-broker", "[twin-broker")
        .replace("Example Broker", "Twin Broker")
        .replace("Broker A", "Twin A")
        .replace("Broker B", "Twin B")
    )
    investments = home / "config" / "investments.toml"
    investments.write_text(INVEST_TOML + "\n" + other, encoding="utf-8")
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out
    assert (home / "archive" / "example-broker" / "2024" / "report.xml").is_file()
    # Without the declared source in config, both candidates match: ambiguous.
    both = INVEST_TOML.replace("[example-broker", "[one-broker") + "\n" + other
    investments.write_text(both, encoding="utf-8")
    write(home / "inbox", "again.xml", bp_samples.BROKER_XML.replace("20240329", "20240330"))
    code, out = run("import")
    assert code == 1
    assert "matches no single configured account" in out and "U1234567" not in out


def test_blueprint_not_listed_by_any_source_fails(home: Path) -> None:
    (home / "config" / "investments.toml").write_text(
        INVEST_TOML.replace('["example-broker-xml"]', "[]"), encoding="utf-8"
    )
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 1 and "no configured source lists blueprint example-broker-xml" in out


def test_duplicate_position_rows_fail_the_file(home: Path) -> None:
    line = (
        '<Position symbol="ABC" assetCategory="STK" currency="USD"'
        ' position="1" markPrice="2" positionValue="2"/>'
    )
    xml = bp_samples.BROKER_XML.replace("<Positions>", "<Positions>" + line + line, 1)
    write(home / "inbox", "dup.xml", xml)
    code, out = run("import")
    assert code == 1
    assert "duplicate position rows for ABC (USD) as of 2024-03-29" in out
    assert "U1234567" not in out
    assert (home / "inbox" / "dup.xml").is_file()
    assert repo(home).list_batches() == []


def test_duplicate_balance_rows_fail_the_file(home: Path) -> None:
    cash = '<CashLine currency="USD" endingCash="5"/>'
    xml = bp_samples.BROKER_XML.replace("<Cash>", "<Cash>" + cash, 1)
    write(home / "inbox", "dup.xml", xml)
    code, out = run("import")
    assert code == 1
    assert "duplicate balance rows in USD as of 2024-03-29" in out


def test_unexpected_error_is_isolated_per_file(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = XmlParser.parse
    state = {"n": 0}

    def flaky(self: XmlParser, path: Path, blueprint: Blueprint) -> ParseResult:
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("secret 123456 value")
        return real(self, path, blueprint)

    monkeypatch.setattr(XmlParser, "parse", flaky)
    write(home / "inbox", "a.xml", bp_samples.BROKER_XML)
    write(home / "inbox", "b.xml", bp_samples.BROKER_XML.replace("20240329", "20240330"))
    code, out = run("import")
    assert code == 1
    assert "failed a.xml: unexpected error (RuntimeError)" in out
    assert "secret" not in out and "imported b.xml" in out
    assert (home / "inbox" / "a.xml").is_file()


def test_show_positions_uses_latest_snapshot_on_or_before_date(home: Path) -> None:
    friday = bp_samples.BROKER_XML
    next_week = bp_samples.BROKER_XML.replace("20240329", "20240402")
    write(home / "inbox", "fri.xml", friday)
    write(home / "inbox", "tue.xml", next_week)
    assert run("import")[0] == 0
    code, out = run("show", "positions", "--date", "2024-03-31")  # a Sunday
    assert code == 0 and "2024-03-29" in out and "2024-04-02" not in out
    code, out = run("show", "positions", "--date", "2024-04-02")
    assert "2024-04-02" in out and "2024-03-29" not in out
    code, out = run("show", "positions", "--date", "2024-03-01")
    assert "No positions found" in out


def _one_account_report(*positions: str) -> str:
    return (
        "<Report><Statements>"
        '<Statement accountId="U1234567" toDate="20240329"><Positions>'
        + "".join(positions)
        + '</Positions><Cash><CashLine currency="USD" endingCash="1"/></Cash>'
        "</Statement></Statements></Report>"
    )


def test_snapshot_reimport_drops_removed_positions(home: Path) -> None:
    abc = (
        '<Position symbol="ABC" assetCategory="STK" currency="USD"'
        ' position="10" markPrice="12.5" positionValue="125"/>'
    )
    xyz = (
        '<Position symbol="XYZ" assetCategory="STK" currency="USD"'
        ' position="2" markPrice="50" positionValue="100"/>'
    )
    write(home / "inbox", "first.xml", _one_account_report(abc, xyz))
    code, out = run("import")
    assert code == 0 and "positions=2" in out
    code, out = run("show", "positions")
    assert "ABC" in out and "XYZ" in out

    write(home / "inbox", "second.xml", _one_account_report(abc))
    code, out = run("import")
    assert code == 0 and "positions=1" in out

    code, out = run("show", "positions", "--date", "2024-03-29")
    assert "ABC" in out and "XYZ" not in out
    stored = repo(home).get_positions()
    assert [p.instrument.symbol for p in stored] == ["ABC"]
    assert len(repo(home).list_batches()) == 2
