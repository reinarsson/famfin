from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from famfin.adapters.filestore import FilesystemStore
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.cli.main import app
from famfin.domain.model import (
    Account,
    AssetClass,
    BalanceSnapshot,
    ImportBatch,
    Instrument,
    PositionSnapshot,
    Transaction,
)
from famfin.domain.money import Money
from famfin.ports import LedgerError

ACCOUNT = Account("demo-main", "demo", "Main", "ann", "CHF", "bank")
DAY = date(2025, 1, 31)


def batch(n: int = 1, sha: str = "a" * 64, version: int = 1) -> ImportBatch:
    return ImportBatch(
        id=f"b{n}",
        file_sha256=sha,
        file_name=f"file{n}.csv",
        blueprint_id="demo-csv",
        blueprint_version=version,
        imported_at=datetime(2025, 2, n, 12, 0, tzinfo=UTC),
        counts={"positions": 1},
        warnings=("careful",),
    )


def txn(fp: str, batch_id: str = "b1", amount: str = "-12.30") -> Transaction:
    return Transaction(
        id=f"t-{fp}",
        account_id=ACCOUNT.id,
        booking_date=DAY,
        value_date=DAY,
        amount=Money(Decimal(amount), "CHF"),
        original_amount=Money(Decimal("10.1"), "EUR"),
        description="Coffee",
        counterparty=None,
        reference=None,
        fingerprint=fp,
        category_id=None,
        transfer_id=None,
        batch_id=batch_id,
    )


def pos(qty: str, batch_id: str = "b1", day: date = DAY, symbol: str = "ABC") -> PositionSnapshot:
    return PositionSnapshot(
        account_id=ACCOUNT.id,
        as_of=day,
        instrument=Instrument(symbol, "XX0000000000", AssetClass.STOCK, "USD"),
        quantity=Decimal(qty),
        price=Money(Decimal("1.123456789"), "USD"),
        market_value=Money(Decimal("5.5"), "USD"),
        cost_basis=Money(Decimal("4"), "USD"),
        batch_id=batch_id,
    )


def bal(amount: str, batch_id: str = "b1") -> BalanceSnapshot:
    return BalanceSnapshot(ACCOUNT.id, DAY, Money(Decimal(amount), "CHF"), batch_id)


def stored_fingerprints(db: Path) -> set[str]:
    with closing(sqlite3.connect(db)) as conn:
        return {r[0] for r in conn.execute("SELECT fingerprint FROM transactions")}


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "data" / "famfin.db"


@pytest.fixture
def repo(db: Path) -> SqliteLedgerRepository:
    return SqliteLedgerRepository(db)


def test_schema_version_and_reopen(tmp_path: Path) -> None:
    path = tmp_path / "db" / "famfin.db"
    SqliteLedgerRepository(path)
    SqliteLedgerRepository(path)
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
    with pytest.raises(RuntimeError, match="newer"):
        SqliteLedgerRepository(path)


def test_batch_identity_and_listing(repo: SqliteLedgerRepository) -> None:
    assert not repo.batch_exists("a" * 64, "demo-csv", 1)
    repo.save_batch(batch(1), [], [], [], [ACCOUNT])
    assert repo.batch_exists("a" * 64, "demo-csv", 1)
    assert not repo.batch_exists("a" * 64, "demo-csv", 2)
    assert not repo.batch_exists("b" * 64, "demo-csv", 1)
    with pytest.raises(LedgerError):
        repo.save_batch(replace(batch(2), id="other"), [], [], [], [ACCOUNT])
    repo.save_batch(batch(3, sha="c" * 64), [], [], [], [ACCOUNT])
    listed = repo.list_batches()
    assert [b.id for b in listed] == ["b3", "b1"]
    assert listed[1].counts == {"positions": 1}
    assert listed[1].warnings == ("careful",)
    assert listed[1].imported_at == batch(1).imported_at


def test_decimal_round_trip_exact(repo: SqliteLedgerRepository, db: Path) -> None:
    repo.save_batch(batch(1), [txn("f1")], [bal("1000.10")], [pos("0.1000000001")], [ACCOUNT])
    [p] = repo.get_positions()
    assert p.quantity == Decimal("0.1000000001")
    assert p.price.amount == Decimal("1.123456789")
    assert p.cost_basis == Money(Decimal("4"), "USD")
    assert p.instrument == Instrument("ABC", "XX0000000000", AssetClass.STOCK, "USD")
    assert stored_fingerprints(db) == {"f1"}
    assert repo.accounts() == [ACCOUNT]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT amount FROM transactions").fetchone()[0] == "-12.30"
        assert conn.execute("SELECT amount FROM balances").fetchone()[0] == "1000.10"


def test_null_cost_basis(repo: SqliteLedgerRepository) -> None:
    repo.save_batch(batch(1), [], [], [replace(pos("1"), cost_basis=None)], [ACCOUNT])
    assert repo.get_positions()[0].cost_basis is None


def test_transactions_deduplicated_by_fingerprint(repo: SqliteLedgerRepository, db: Path) -> None:
    repo.save_batch(batch(1), [txn("f1"), txn("f2")], [], [], [ACCOUNT])
    repo.save_batch(batch(2, sha="c" * 64), [txn("f2", "b2"), txn("f3", "b2")], [], [], [ACCOUNT])
    assert stored_fingerprints(db) == {"f1", "f2", "f3"}


def test_position_snapshot_replaced_by_newer_batch(repo: SqliteLedgerRepository) -> None:
    other_day = date(2025, 1, 30)
    repo.save_batch(
        batch(1),
        [],
        [],
        [pos("1"), pos("5", symbol="XYZ"), pos("7", day=other_day, symbol="OLD")],
        [ACCOUNT],
    )
    repo.save_batch(batch(2, sha="c" * 64), [], [], [pos("2", "b2")], [ACCOUNT])
    by_symbol = {p.instrument.symbol: p for p in repo.get_positions()}
    assert set(by_symbol) == {"ABC"}  # XYZ is absent from the newer snapshot: gone
    assert by_symbol["ABC"].quantity == Decimal("2")
    assert by_symbol["ABC"].batch_id == "b2"
    # a different as_of is a different snapshot and is untouched
    assert [p.instrument.symbol for p in repo.get_positions(as_of=other_day)] == ["OLD"]


def test_same_symbol_different_isin_are_distinct(repo: SqliteLedgerRepository) -> None:
    first = pos("1")
    second = replace(pos("2"), instrument=replace(first.instrument, isin="YY1111111111"))
    no_isin = replace(pos("3"), instrument=replace(first.instrument, isin=None))
    repo.save_batch(batch(1), [], [], [first, second, no_isin], [ACCOUNT])
    got = {p.instrument.isin: p.quantity for p in repo.get_positions()}
    assert got == {"XX0000000000": 1, "YY1111111111": 2, None: 3}


def test_other_constraint_errors_are_not_swallowed(repo: SqliteLedgerRepository) -> None:
    clash = replace(txn("f2"), fingerprint="f2", id="t-f1")  # same primary key as f1
    with pytest.raises(LedgerError):
        repo.save_batch(batch(1), [txn("f1"), clash], [], [], [ACCOUNT])
    assert repo.list_batches() == []


def test_naive_imported_at_rejected_and_offsets_normalised(repo: SqliteLedgerRepository) -> None:
    naive = replace(batch(1), imported_at=datetime(2025, 2, 1, 12, 0))
    with pytest.raises(ValueError, match="timezone-aware"):
        repo.save_batch(naive, [], [], [], [ACCOUNT])
    plus5 = timezone(timedelta(hours=5))
    early = replace(batch(1), imported_at=datetime(2025, 2, 1, 14, 0, tzinfo=plus5))  # 09:00Z
    late = replace(batch(2, sha="c" * 64), imported_at=datetime(2025, 2, 1, 10, 0, tzinfo=UTC))
    repo.save_batch(early, [], [], [], [ACCOUNT])
    repo.save_batch(late, [], [], [], [ACCOUNT])
    assert [b.id for b in repo.list_batches()] == ["b2", "b1"]
    assert repo.list_batches()[1].imported_at == datetime(2025, 2, 1, 9, 0, tzinfo=UTC)


def test_balance_snapshot_replaced(repo: SqliteLedgerRepository, db: Path) -> None:
    repo.save_batch(batch(1), [], [bal("1")], [], [ACCOUNT])
    repo.save_batch(batch(2, sha="c" * 64), [], [bal("2", "b2")], [], [ACCOUNT])
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT amount, batch_id FROM balances").fetchall()
    assert rows == [("2", "b2")]
    repo.save_batch(
        batch(3, sha="d" * 64),
        [],
        [replace(bal("9", "b3"), balance=Money(Decimal("9"), "USD"))],
        [],
        [ACCOUNT],
    )
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT amount, currency FROM balances").fetchall()
    assert rows == [("9", "USD")]  # whole (account, as_of) snapshot replaced


def test_get_positions_latest_and_filters(repo: SqliteLedgerRepository) -> None:
    other = replace(ACCOUNT, id="demo-other", alias="Other")
    old, new = date(2025, 1, 1), date(2025, 1, 31)
    repo.save_batch(
        batch(1),
        [],
        [],
        [pos("1", day=old), pos("2", day=new), replace(pos("3", day=old), account_id=other.id)],
        [ACCOUNT, other],
    )
    latest = {(p.account_id, p.as_of) for p in repo.get_positions()}
    assert latest == {(ACCOUNT.id, new), (other.id, old)}
    assert [p.quantity for p in repo.get_positions(as_of=old, account_id=ACCOUNT.id)] == [1]
    assert [p.as_of for p in repo.get_positions(account_id=ACCOUNT.id)] == [new]
    assert repo.get_positions(as_of=date(2000, 1, 1)) == []


def test_save_batch_rolls_back_on_failure(repo: SqliteLedgerRepository, db: Path) -> None:
    broken = replace(pos("1"), account_id="not-an-account")
    with pytest.raises(LedgerError):
        repo.save_batch(batch(1), [txn("f1")], [bal("1")], [broken], [ACCOUNT])
    assert repo.list_batches() == []
    assert repo.accounts() == []
    assert stored_fingerprints(db) == set()
    assert not repo.batch_exists("a" * 64, "demo-csv", 1)


def test_filestore_list_hash_archive(tmp_path: Path) -> None:
    store = FilesystemStore(tmp_path)
    assert store.list_inbox() == []
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "subdir").mkdir()
    (inbox / "b.csv").write_text("two", encoding="utf-8")
    (inbox / "a.csv").write_text("one", encoding="utf-8")
    assert [p.name for p in store.list_inbox()] == ["a.csv", "b.csv"]
    assert store.sha256(inbox / "a.csv") == (
        "7692c3ad3540bb803c020b3aee66cd8887123234ea0c6e7143c0add73ff431ed"
    )

    first = store.archive(inbox / "a.csv", "demo", 2025)
    assert first == tmp_path / "archive" / "demo" / "2025" / "a.csv"
    assert not (inbox / "a.csv").exists()
    (inbox / "a.csv").write_text("again", encoding="utf-8")
    second = store.archive(inbox / "a.csv", "demo", 2025)
    assert second.name == "a-1.csv"
    (inbox / "a.csv").write_text("third", encoding="utf-8")
    assert store.archive(inbox / "a.csv", "demo", 2025).name == "a-2.csv"
    assert first.read_text(encoding="utf-8") == "one"
    assert second.read_text(encoding="utf-8") == "again"


def test_batches_list_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runner = CliRunner()
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "home"))
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["batches", "list"])
    assert result.exit_code == 0
    assert "No batches" in result.output

    repo = SqliteLedgerRepository(tmp_path / "home" / "data" / "famfin.db")
    repo.save_batch(batch(1), [], [], [], [ACCOUNT])
    repo.save_batch(batch(2, sha="c" * 64), [], [], [], [ACCOUNT])
    result = runner.invoke(app, ["batches", "list"])
    assert result.exit_code == 0
    assert "demo-csv@1" in result.output
    assert result.output.index("file2.csv") < result.output.index("file1.csv")
