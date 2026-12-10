"""SQLite LedgerRepository adapter."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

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

SCHEMA_VERSION = 1

_SCHEMA = (
    """
    CREATE TABLE batches (
        id TEXT PRIMARY KEY,
        file_sha256 TEXT NOT NULL,
        file_name TEXT NOT NULL,
        blueprint_id TEXT NOT NULL,
        blueprint_version INTEGER NOT NULL,
        imported_at TEXT NOT NULL,
        counts TEXT NOT NULL,
        warnings TEXT NOT NULL,
        UNIQUE (file_sha256, blueprint_id, blueprint_version)
    )
    """,
    """
    CREATE TABLE accounts (
        id TEXT PRIMARY KEY,
        source_id TEXT NOT NULL,
        alias TEXT NOT NULL,
        owner TEXT NOT NULL,
        currency TEXT NOT NULL,
        kind TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE transactions (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES accounts (id),
        booking_date TEXT NOT NULL,
        value_date TEXT NOT NULL,
        amount TEXT NOT NULL,
        currency TEXT NOT NULL,
        original_amount TEXT,
        original_currency TEXT,
        description TEXT NOT NULL,
        counterparty TEXT,
        reference TEXT,
        fingerprint TEXT NOT NULL UNIQUE,
        category_id TEXT,
        transfer_id TEXT,
        batch_id TEXT NOT NULL REFERENCES batches (id)
    )
    """,
    """
    CREATE TABLE balances (
        account_id TEXT NOT NULL REFERENCES accounts (id),
        as_of TEXT NOT NULL,
        currency TEXT NOT NULL,
        amount TEXT NOT NULL,
        batch_id TEXT NOT NULL REFERENCES batches (id),
        PRIMARY KEY (account_id, as_of, currency)
    )
    """,
    """
    CREATE TABLE positions (
        account_id TEXT NOT NULL REFERENCES accounts (id),
        as_of TEXT NOT NULL,
        symbol TEXT NOT NULL,
        currency TEXT NOT NULL,
        isin TEXT,
        asset_class TEXT NOT NULL,
        quantity TEXT NOT NULL,
        price TEXT NOT NULL,
        price_currency TEXT NOT NULL,
        market_value TEXT NOT NULL,
        market_value_currency TEXT NOT NULL,
        cost_basis TEXT,
        cost_basis_currency TEXT,
        batch_id TEXT NOT NULL REFERENCES batches (id),
        isin_key TEXT NOT NULL,
        PRIMARY KEY (account_id, as_of, symbol, currency, isin_key)
    )
    """,
)


def _money_or_none(amount: str | None, currency: str | None) -> Money | None:
    if amount is None or currency is None:
        return None
    return Money(Decimal(amount), currency)


class SqliteLedgerRepository:
    """LedgerRepository backed by a SQLite database in the famfin home.

    Amounts are stored as TEXT holding the exact Decimal, never as floats.

    Args:
        db_path: Path to the SQLite database file.
    """

    def __init__(self, db_path: Path) -> None:
        """Open (or create) the SQLite database at *db_path* and ensure the schema.

        Args:
            db_path: Path to the ``famfin.db`` file.

        Raises:
            RuntimeError: If the database has a newer schema version than supported.
        """
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise RuntimeError(f"database schema version {version} is newer than supported")
            if version == 0:
                conn.execute("BEGIN")
                for statement in _SCHEMA:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                conn.execute("COMMIT")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def save_batch(
        self,
        batch: ImportBatch,
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
        accounts: list[Account],
    ) -> None:
        """Persist a complete import batch atomically (all or nothing).

        Raises:
            LedgerError: On any database error (nothing is written).

        Args:
            batch: The import batch record.
            transactions: Transaction rows to insert (duplicates skipped by fingerprint).
            balances: Balance snapshots to upsert by (account_id, as_of, currency).
            positions: Position snapshots to upsert by (account_id, as_of, symbol, currency).
            accounts: Accounts referenced in this batch (upserted by id).
        """
        try:
            with closing(self._connect()) as conn:
                conn.execute("BEGIN")
                try:
                    self._write_batch(conn, batch, transactions, balances, positions, accounts)
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
        except sqlite3.Error as exc:
            raise LedgerError("database error while saving the batch") from exc

    @staticmethod
    def _write_batch(
        conn: sqlite3.Connection,
        batch: ImportBatch,
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
        accounts: list[Account],
    ) -> None:
        imported_at = batch.imported_at
        if imported_at.tzinfo is None:
            raise ValueError("batch.imported_at must be timezone-aware")
        conn.execute(
            "INSERT INTO batches VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                batch.id,
                batch.file_sha256,
                batch.file_name,
                batch.blueprint_id,
                batch.blueprint_version,
                imported_at.astimezone(UTC).isoformat(),
                json.dumps(batch.counts, sort_keys=True),
                json.dumps(list(batch.warnings)),
            ),
        )
        conn.executemany(
            "INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
            "source_id = excluded.source_id, alias = excluded.alias, owner = excluded.owner, "
            "currency = excluded.currency, kind = excluded.kind",
            [(a.id, a.source_id, a.alias, a.owner, a.currency, a.kind) for a in accounts],
        )
        conn.executemany(
            "INSERT INTO transactions VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (fingerprint) DO NOTHING",
            [
                (
                    t.id,
                    t.account_id,
                    t.booking_date.isoformat(),
                    t.value_date.isoformat(),
                    str(t.amount.amount),
                    t.amount.currency,
                    str(t.original_amount.amount) if t.original_amount else None,
                    t.original_amount.currency if t.original_amount else None,
                    t.description,
                    t.counterparty,
                    t.reference,
                    t.fingerprint,
                    t.category_id,
                    t.transfer_id,
                    t.batch_id,
                )
                for t in transactions
            ],
        )
        # A newer import replaces the whole snapshot of each (account, as_of) it contains.
        conn.executemany(
            "DELETE FROM balances WHERE account_id = ? AND as_of = ?",
            {(b.account_id, b.as_of.isoformat()) for b in balances},
        )
        conn.executemany(
            "DELETE FROM positions WHERE account_id = ? AND as_of = ?",
            {(p.account_id, p.as_of.isoformat()) for p in positions},
        )
        conn.executemany(
            "INSERT INTO balances VALUES (?, ?, ?, ?, ?)",
            [
                (
                    b.account_id,
                    b.as_of.isoformat(),
                    b.balance.currency,
                    str(b.balance.amount),
                    b.batch_id,
                )
                for b in balances
            ],
        )
        conn.executemany(
            "INSERT INTO positions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    p.account_id,
                    p.as_of.isoformat(),
                    p.instrument.symbol,
                    p.instrument.currency,
                    p.instrument.isin,
                    p.instrument.asset_class.value,
                    str(p.quantity),
                    str(p.price.amount),
                    p.price.currency,
                    str(p.market_value.amount),
                    p.market_value.currency,
                    str(p.cost_basis.amount) if p.cost_basis else None,
                    p.cost_basis.currency if p.cost_basis else None,
                    p.batch_id,
                    p.instrument.isin or "",
                )
                for p in positions
            ],
        )

    def batch_exists(self, file_sha256: str, blueprint_id: str, blueprint_version: int) -> bool:
        """Return True if this exact (file, blueprint, version) has been imported.

        Args:
            file_sha256: SHA-256 hex digest of the file.
            blueprint_id: Blueprint format id.
            blueprint_version: Blueprint version number.
        """
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM batches WHERE file_sha256 = ? AND blueprint_id = ? "
                "AND blueprint_version = ?",
                (file_sha256, blueprint_id, blueprint_version),
            ).fetchone()
        return row is not None

    def list_batches(self) -> list[ImportBatch]:
        """Return all import batches, newest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, file_sha256, file_name, blueprint_id, blueprint_version, "
                "imported_at, counts, warnings FROM batches "
                "ORDER BY imported_at DESC, rowid DESC"
            ).fetchall()
        return [
            ImportBatch(
                id=r[0],
                file_sha256=r[1],
                file_name=r[2],
                blueprint_id=r[3],
                blueprint_version=r[4],
                imported_at=datetime.fromisoformat(r[5]),
                counts=json.loads(r[6]),
                warnings=tuple(json.loads(r[7])),
            )
            for r in rows
        ]

    def accounts(self) -> list[Account]:
        """Return all stored accounts, ordered by id."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, source_id, alias, owner, currency, kind FROM accounts ORDER BY id"
            ).fetchall()
        return [
            Account(id=r[0], source_id=r[1], alias=r[2], owner=r[3], currency=r[4], kind=r[5])
            for r in rows
        ]

    def existing_fingerprints(self, account_id: str) -> set[str]:
        """Return the fingerprints of all stored transactions of *account_id*.

        Args:
            account_id: Account to look up.
        """
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT fingerprint FROM transactions WHERE account_id = ?", (account_id,)
            ).fetchall()
        return {r[0] for r in rows}

    def get_positions(
        self,
        as_of: date | None = None,
        account_id: str | None = None,
    ) -> list[PositionSnapshot]:
        """Return position snapshots, optionally filtered.

        Args:
            as_of: Per account, the latest snapshot on or before this date. If None, the
                latest snapshot per account.
            account_id: Restrict to this account id (all if None).
        """
        sql = (
            "SELECT account_id, as_of, symbol, currency, isin, asset_class, quantity, price, "
            "price_currency, market_value, market_value_currency, cost_basis, "
            "cost_basis_currency, batch_id FROM positions AS p WHERE 1 = 1"
        )
        params: list[str] = []
        if as_of is None:
            sql += (
                " AND p.as_of = (SELECT MAX(as_of) FROM positions WHERE account_id = p.account_id)"
            )
        else:
            sql += (
                " AND p.as_of = (SELECT MAX(as_of) FROM positions "
                "WHERE account_id = p.account_id AND as_of <= ?)"
            )
            params.append(as_of.isoformat())
        if account_id is not None:
            sql += " AND p.account_id = ?"
            params.append(account_id)
        sql += " ORDER BY p.account_id, p.as_of, p.symbol, p.currency"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            PositionSnapshot(
                account_id=r[0],
                as_of=date.fromisoformat(r[1]),
                instrument=Instrument(
                    symbol=r[2], isin=r[4], asset_class=AssetClass(r[5]), currency=r[3]
                ),
                quantity=Decimal(r[6]),
                price=Money(Decimal(r[7]), r[8]),
                market_value=Money(Decimal(r[9]), r[10]),
                cost_basis=_money_or_none(r[11], r[12]),
                batch_id=r[13],
            )
            for r in rows
        ]
