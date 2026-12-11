from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from ledger_helpers import ACCOUNT, bal, batch, pos, stored_fingerprints, txn
from sqlalchemy import Connection, create_engine, update
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.exc import OperationalError, StatementError

from famfin.adapters import sqlite_schema as schema
from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.adapters.sqlite_schema import DecimalText
from famfin.app.processors import Deduplicator
from famfin.ports import LedgerError

SQLITE = sqlite_dialect.dialect()

PREVIOUS_DDL = (
    """CREATE TABLE batches (
        id TEXT PRIMARY KEY, file_sha256 TEXT NOT NULL, file_name TEXT NOT NULL,
        blueprint_id TEXT NOT NULL, blueprint_version INTEGER NOT NULL,
        imported_at TEXT NOT NULL, counts TEXT NOT NULL, warnings TEXT NOT NULL,
        UNIQUE (file_sha256, blueprint_id, blueprint_version))""",
    """CREATE TABLE accounts (
        id TEXT PRIMARY KEY, source_id TEXT NOT NULL, alias TEXT NOT NULL,
        owner TEXT NOT NULL, currency TEXT NOT NULL, kind TEXT NOT NULL)""",
    """CREATE TABLE transactions (
        id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts (id),
        booking_date TEXT NOT NULL, value_date TEXT NOT NULL, amount TEXT NOT NULL,
        currency TEXT NOT NULL, original_amount TEXT, original_currency TEXT,
        description TEXT NOT NULL, counterparty TEXT, reference TEXT,
        fingerprint TEXT NOT NULL UNIQUE, category_id TEXT, transfer_id TEXT,
        batch_id TEXT NOT NULL REFERENCES batches (id))""",
    """CREATE TABLE balances (
        account_id TEXT NOT NULL REFERENCES accounts (id), as_of TEXT NOT NULL,
        currency TEXT NOT NULL, amount TEXT NOT NULL,
        batch_id TEXT NOT NULL REFERENCES batches (id),
        PRIMARY KEY (account_id, as_of, currency))""",
    """CREATE TABLE positions (
        account_id TEXT NOT NULL REFERENCES accounts (id), as_of TEXT NOT NULL,
        symbol TEXT NOT NULL, currency TEXT NOT NULL, isin TEXT, asset_class TEXT NOT NULL,
        quantity TEXT NOT NULL, price TEXT NOT NULL, price_currency TEXT NOT NULL,
        market_value TEXT NOT NULL, market_value_currency TEXT NOT NULL,
        cost_basis TEXT, cost_basis_currency TEXT,
        batch_id TEXT NOT NULL REFERENCES batches (id), isin_key TEXT NOT NULL,
        PRIMARY KEY (account_id, as_of, symbol, currency, isin_key))""",
)


def test_get_positions_every_filter_combination(repo: SqliteLedgerRepository) -> None:
    other = replace(ACCOUNT, id="demo-other", alias="Other")
    d1, d2, d3 = date(2025, 1, 1), date(2025, 1, 15), date(2025, 1, 31)
    repo.save_batch(
        batch(1),
        [],
        [],
        [
            pos("1", day=d1),
            pos("2", day=d3),
            replace(pos("3", day=d1), account_id=other.id),
            replace(pos("4", day=d2), account_id=other.id),
        ],
        [ACCOUNT, other],
        rates=[],
    )

    def got(
        as_of: date | None = None, account_id: str | None = None
    ) -> list[tuple[str, date, int]]:
        found = repo.get_positions(as_of=as_of, account_id=account_id)
        return [(p.account_id, p.as_of, int(p.quantity)) for p in found]

    a, o = ACCOUNT.id, other.id
    assert got() == [(a, d3, 2), (o, d2, 4)]  # none: latest per account
    assert got(as_of=d2) == [(a, d1, 1), (o, d2, 4)]  # as_of only: latest on or before
    assert got(as_of=date(2025, 1, 10)) == [(a, d1, 1), (o, d1, 3)]
    assert got(as_of=date(2024, 12, 31)) == []
    assert got(account_id=o) == [(o, d2, 4)]  # account only
    assert got(account_id="missing") == []
    assert got(as_of=d2, account_id=a) == [(a, d1, 1)]  # both
    assert got(as_of=d3, account_id=o) == [(o, d2, 4)]


def test_same_day_identical_transactions_in_one_file_are_both_kept(
    repo: SqliteLedgerRepository,
) -> None:
    first = replace(txn(""), id="", batch_id="")
    stamped = Deduplicator().deduplicate([first, first], batch(1))
    assert stamped[0].fingerprint != stamped[1].fingerprint
    result = repo.save_batch(batch(1), stamped, [], [], [ACCOUNT], rates=[])
    assert (result.transactions_inserted, result.transactions_skipped) == (2, 0)
    assert repo.list_batches()[0].counts == {"positions": 1, "transactions": 2}


def test_overlapping_reimport_inserts_only_new_rows(repo: SqliteLedgerRepository, db: Path) -> None:
    first = repo.save_batch(
        batch(1), [txn("f1"), txn("f2"), txn("f3")], [], [], [ACCOUNT], rates=[]
    )
    assert (first.transactions_inserted, first.transactions_skipped) == (3, 0)
    overlap = [txn("f2", "b2"), txn("f3", "b2"), txn("f4", "b2")]
    second = repo.save_batch(batch(2, sha="c" * 64), overlap, [], [], [ACCOUNT], rates=[])
    assert (second.transactions_inserted, second.transactions_skipped) == (1, 2)
    assert stored_fingerprints(db) == {"f1", "f2", "f3", "f4"}
    newest, oldest = repo.list_batches()
    assert newest.counts["transactions"] == 1
    assert newest.warnings == ("careful", "2 duplicate transaction(s) skipped")
    assert oldest.counts["transactions"] == 3
    assert oldest.warnings == ("careful",)
    with closing(sqlite3.connect(db)) as conn:
        owners = dict(conn.execute("SELECT fingerprint, batch_id FROM transactions"))
    assert owners == {"f1": "b1", "f2": "b1", "f3": "b1", "f4": "b2"}


def test_decimal_text_round_trip_and_float_rejection(
    repo: SqliteLedgerRepository, db: Path
) -> None:
    exact = Decimal("0.123456789012345678901234567890")
    repo.save_batch(
        batch(1), [txn("f1", amount="5.000")], [bal("1E+3")], [pos(str(exact))], [ACCOUNT], rates=[]
    )
    [p] = repo.get_positions()
    assert p.quantity == exact and str(p.quantity) == str(exact)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT amount FROM transactions").fetchone()[0] == "5.000"
        assert conn.execute("SELECT typeof(quantity) FROM positions").fetchone()[0] == "text"
    dtype = DecimalText()
    assert dtype.process_bind_param(None, SQLITE) is None
    assert dtype.process_result_value(None, SQLITE) is None
    for bad in (1.5, 1, "1.5"):
        with pytest.raises(TypeError, match="Decimal only"):
            dtype.process_bind_param(bad, SQLITE)
    engine = create_engine(f"sqlite:///{db}")
    with pytest.raises(StatementError), engine.begin() as conn:
        conn.execute(update(schema.balances).values(amount=1.5))
    engine.dispose()
    assert [b.id for b in repo.list_batches()] == ["b1"]


def test_opens_database_created_with_previous_schema(db: Path) -> None:
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as conn:
        for ddl in PREVIOUS_DDL:
            conn.execute(ddl)
        conn.execute("PRAGMA user_version = 1")
        conn.execute(
            "INSERT INTO accounts VALUES ('demo-main', 'demo', 'Main', 'ann', 'CHF', 'bank')"
        )
        conn.execute(
            "INSERT INTO batches VALUES ('b0', ?, 'old.csv', 'demo-csv', 1, "
            "'2025-01-01T00:00:00+00:00', '{\"transactions\": 1}', '[]')",
            ("e" * 64,),
        )
        conn.execute(
            "INSERT INTO transactions VALUES ('t0', 'demo-main', '2025-01-01', '2025-01-01', "
            "'-1.50', 'CHF', NULL, NULL, 'Old', NULL, NULL, 'f0', NULL, NULL, 'b0')"
        )
        conn.commit()
    repo = SqliteLedgerRepository(db)
    assert repo.accounts() == [ACCOUNT]
    assert repo.batch_exists("e" * 64, "demo-csv", 1)
    result = repo.save_batch(batch(1), [txn("f0"), txn("f1")], [], [pos("1")], [ACCOUNT], rates=[])
    assert (result.transactions_inserted, result.transactions_skipped) == (1, 1)
    assert [p.quantity for p in repo.get_positions()] == [1]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


def test_foreign_keys_enforced(repo: SqliteLedgerRepository) -> None:
    orphan = replace(txn("f1"), account_id="nobody")
    with pytest.raises(LedgerError):
        repo.save_batch(batch(1), [orphan], [], [], [ACCOUNT], rates=[])
    assert repo.list_batches() == []


def test_schema_creation_is_all_or_nothing(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = schema.metadata.create_all

    def create_then_fail(bind: Connection, *args: object, **kwargs: object) -> None:
        original(bind)
        raise OperationalError("boom", None, Exception("boom"))

    monkeypatch.setattr(schema.metadata, "create_all", create_then_fail)
    with pytest.raises(LedgerError):
        SqliteLedgerRepository(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    monkeypatch.undo()
    SqliteLedgerRepository(db).close()  # a clean retry creates everything
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


def test_ledger_errors_carry_no_values(repo: SqliteLedgerRepository) -> None:
    secret = "SENTINEL-DESCRIPTION-91827"
    orphan = replace(txn("f1"), account_id="nobody", description=secret)
    with pytest.raises(LedgerError) as caught:
        repo.save_batch(batch(1), [orphan], [], [], [ACCOUNT], rates=[])
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    assert secret not in str(caught.value)
    assert "-12.30" not in str(caught.value)


def test_old_sqlite_is_refused_with_a_clear_error(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 31, 1))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.31.1")
    with pytest.raises(LedgerError, match=r"SQLite 3\.35 or newer is required.*3\.31\.1"):
        SqliteLedgerRepository(db)
