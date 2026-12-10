"""SQLite LedgerRepository adapter on SQLAlchemy Core."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Connection,
    Engine,
    and_,
    create_engine,
    delete,
    event,
    func,
    literal_column,
    select,
    text,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from famfin.adapters import sqlite_schema as schema
from famfin.adapters.sqlite_schema import SCHEMA_VERSION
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
from famfin.ports import LedgerError, SaveResult, skipped_warning

__all__ = ["SCHEMA_VERSION", "SqliteLedgerRepository"]


MIN_SQLITE_VERSION = (3, 35, 0)  # INSERT ... RETURNING


def _money_or_none(amount: Decimal | None, currency: str | None) -> Money | None:
    if amount is None or currency is None:
        return None
    return Money(amount, currency)


def _on_connect(dbapi_connection: Any, _record: Any) -> None:
    """Take transaction control from pysqlite and enforce foreign keys."""
    dbapi_connection.isolation_level = None
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


def _on_begin(conn: Connection) -> None:
    """Emit an explicit BEGIN so every SQLAlchemy transaction is a real SQLite transaction."""
    conn.exec_driver_sql("BEGIN")


class SqliteLedgerRepository:
    """LedgerRepository backed by a SQLite database in the famfin home.

    Amounts are stored as exact TEXT through ``DecimalText``, never as floats.

    Args:
        db_path: Path to the SQLite database file.
    """

    def __init__(self, db_path: Path) -> None:
        """Open (or create) the SQLite database at *db_path* and ensure the schema.

        Args:
            db_path: Path to the ``famfin.db`` file.

        Raises:
            RuntimeError: If the database has a newer schema version than supported.
            LedgerError: If SQLite is too old, or on a database error while opening.
        """
        if sqlite3.sqlite_version_info < MIN_SQLITE_VERSION:
            needed = ".".join(map(str, MIN_SQLITE_VERSION[:2]))
            raise LedgerError(
                f"SQLite {needed} or newer is required; this Python uses SQLite "
                f"{sqlite3.sqlite_version}"
            )
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._engine: Engine = create_engine(
            URL.create("sqlite", database=str(db_path)), poolclass=NullPool
        )
        event.listen(self._engine, "connect", _on_connect)
        event.listen(self._engine, "begin", _on_begin)
        try:
            with self._engine.begin() as conn:
                version = int(conn.execute(text("PRAGMA user_version")).scalar_one())
                if version > SCHEMA_VERSION:
                    raise RuntimeError(f"database schema version {version} is newer than supported")
                if version == 0:
                    # One explicit transaction: the schema and its version appear together.
                    schema.metadata.create_all(conn)
                    conn.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
        except SQLAlchemyError:
            # `from None`: the SQLAlchemy message can echo statement parameters (S5).
            raise LedgerError("database error while opening the ledger") from None

    def close(self) -> None:
        """Dispose the engine and release the database file."""
        self._engine.dispose()

    def save_batch(
        self,
        batch: ImportBatch,
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
        accounts: list[Account],
    ) -> SaveResult:
        """Persist a complete import batch atomically (all or nothing).

        The batch row is written first, then the records; afterwards the row's counts are
        updated to the transactions actually inserted, and a skipped-duplicates warning is
        appended when the database ignored rows by fingerprint. Each (account, as_of) snapshot
        present in the batch replaces the stored one.

        Args:
            batch: The import batch record.
            transactions: Transaction rows to insert (rows whose fingerprint is stored are
                skipped by ``ON CONFLICT (fingerprint) DO NOTHING``).
            balances: Balance snapshots replacing the stored (account_id, as_of) snapshots.
            positions: Position snapshots replacing the stored (account_id, as_of) snapshots.
            accounts: Accounts referenced in this batch (upserted by id).

        Returns:
            The transaction counts inserted and skipped, as counted by the database.

        Raises:
            ValueError: If ``batch.imported_at`` is not timezone-aware.
            LedgerError: On any database error (nothing is written).
        """
        if batch.imported_at.tzinfo is None:
            raise ValueError("batch.imported_at must be timezone-aware")
        try:
            with self._engine.begin() as conn:
                return self._write_batch(conn, batch, transactions, balances, positions, accounts)
        except SQLAlchemyError:
            raise LedgerError("database error while saving the batch") from None

    @staticmethod
    def _write_batch(
        conn: Connection,
        batch: ImportBatch,
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
        accounts: list[Account],
    ) -> SaveResult:
        conn.execute(
            schema.batches.insert().values(
                id=batch.id,
                file_sha256=batch.file_sha256,
                file_name=batch.file_name,
                blueprint_id=batch.blueprint_id,
                blueprint_version=batch.blueprint_version,
                imported_at=batch.imported_at.astimezone(UTC).isoformat(),
                counts=json.dumps(batch.counts, sort_keys=True),
                warnings=json.dumps(list(batch.warnings)),
            )
        )
        if accounts:
            upsert = sqlite_insert(schema.accounts)
            conn.execute(
                upsert.on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        "source_id": upsert.excluded.source_id,
                        "alias": upsert.excluded.alias,
                        "owner": upsert.excluded.owner,
                        "currency": upsert.excluded.currency,
                        "kind": upsert.excluded.kind,
                    },
                ),
                [
                    {
                        "id": a.id,
                        "source_id": a.source_id,
                        "alias": a.alias,
                        "owner": a.owner,
                        "currency": a.currency,
                        "kind": a.kind,
                    }
                    for a in accounts
                ],
            )
        result = SqliteLedgerRepository._insert_transactions(conn, transactions)
        if transactions:  # a batch without transactions keeps the counts it came with
            counts = {**batch.counts, "transactions": result.transactions_inserted}
            warnings = list(batch.warnings)
            if result.transactions_skipped:
                warnings.append(skipped_warning(result.transactions_skipped))
            conn.execute(
                update(schema.batches)
                .where(schema.batches.c.id == batch.id)
                .values(counts=json.dumps(counts, sort_keys=True), warnings=json.dumps(warnings))
            )
        SqliteLedgerRepository._replace_snapshots(conn, balances, positions)
        return result

    @staticmethod
    def _insert_transactions(conn: Connection, transactions: list[Transaction]) -> SaveResult:
        if not transactions:
            return SaveResult(0, 0)
        # RETURNING yields one row per row actually inserted; skipped conflicts yield none.
        stmt = (
            sqlite_insert(schema.transactions)
            .on_conflict_do_nothing(index_elements=["fingerprint"])
            .returning(schema.transactions.c.fingerprint)
        )
        inserted = len(
            conn.execute(
                stmt,
                [
                    {
                        "id": t.id,
                        "account_id": t.account_id,
                        "booking_date": t.booking_date.isoformat(),
                        "value_date": t.value_date.isoformat(),
                        "amount": t.amount.amount,
                        "currency": t.amount.currency,
                        "original_amount": t.original_amount.amount if t.original_amount else None,
                        "original_currency": t.original_amount.currency
                        if t.original_amount
                        else None,
                        "description": t.description,
                        "counterparty": t.counterparty,
                        "reference": t.reference,
                        "fingerprint": t.fingerprint,
                        "category_id": t.category_id,
                        "transfer_id": t.transfer_id,
                        "batch_id": t.batch_id,
                    }
                    for t in transactions
                ],
            ).all()
        )
        return SaveResult(inserted, len(transactions) - inserted)

    @staticmethod
    def _replace_snapshots(
        conn: Connection,
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
    ) -> None:
        # A newer import replaces the whole snapshot of each (account, as_of) it contains.
        bal, pos = schema.balances.c, schema.positions.c
        for account_id, as_of in {(b.account_id, b.as_of.isoformat()) for b in balances}:
            conn.execute(
                delete(schema.balances).where(
                    and_(bal.account_id == account_id, bal.as_of == as_of)
                )
            )
        for account_id, as_of in {(p.account_id, p.as_of.isoformat()) for p in positions}:
            conn.execute(
                delete(schema.positions).where(
                    and_(pos.account_id == account_id, pos.as_of == as_of)
                )
            )
        if balances:
            conn.execute(
                schema.balances.insert(),
                [
                    {
                        "account_id": b.account_id,
                        "as_of": b.as_of.isoformat(),
                        "currency": b.balance.currency,
                        "amount": b.balance.amount,
                        "batch_id": b.batch_id,
                    }
                    for b in balances
                ],
            )
        if positions:
            conn.execute(
                schema.positions.insert(),
                [
                    {
                        "account_id": p.account_id,
                        "as_of": p.as_of.isoformat(),
                        "symbol": p.instrument.symbol,
                        "currency": p.instrument.currency,
                        "isin": p.instrument.isin,
                        "asset_class": p.instrument.asset_class.value,
                        "quantity": p.quantity,
                        "price": p.price.amount,
                        "price_currency": p.price.currency,
                        "market_value": p.market_value.amount,
                        "market_value_currency": p.market_value.currency,
                        "cost_basis": p.cost_basis.amount if p.cost_basis else None,
                        "cost_basis_currency": p.cost_basis.currency if p.cost_basis else None,
                        "batch_id": p.batch_id,
                        "isin_key": p.instrument.isin or "",
                    }
                    for p in positions
                ],
            )

    def batch_exists(self, file_sha256: str, blueprint_id: str, blueprint_version: int) -> bool:
        """Return True if this exact (file, blueprint, version) has been imported.

        Args:
            file_sha256: SHA-256 hex digest of the file.
            blueprint_id: Blueprint format id.
            blueprint_version: Blueprint version number.

        Raises:
            LedgerError: On a database error.
        """
        stmt = (
            select(schema.batches.c.id)
            .where(
                schema.batches.c.file_sha256 == file_sha256,
                schema.batches.c.blueprint_id == blueprint_id,
                schema.batches.c.blueprint_version == blueprint_version,
            )
            .limit(1)
        )
        try:
            with self._engine.connect() as conn:
                return conn.execute(stmt).first() is not None
        except SQLAlchemyError:
            raise LedgerError("database error while reading batches") from None

    def list_batches(self) -> list[ImportBatch]:
        """Return all import batches, newest first.

        Raises:
            LedgerError: On a database error.
        """
        b = schema.batches.c
        stmt = select(schema.batches).order_by(b.imported_at.desc(), literal_column("rowid").desc())
        try:
            with self._engine.connect() as conn:
                rows = conn.execute(stmt).mappings().all()
        except SQLAlchemyError:
            raise LedgerError("database error while reading batches") from None
        return [
            ImportBatch(
                id=r[b.id],
                file_sha256=r[b.file_sha256],
                file_name=r[b.file_name],
                blueprint_id=r[b.blueprint_id],
                blueprint_version=r[b.blueprint_version],
                imported_at=datetime.fromisoformat(r[b.imported_at]),
                counts=json.loads(r[b.counts]),
                warnings=tuple(json.loads(r[b.warnings])),
            )
            for r in rows
        ]

    def accounts(self) -> list[Account]:
        """Return all stored accounts, ordered by id.

        Raises:
            LedgerError: On a database error.
        """
        a = schema.accounts.c
        try:
            with self._engine.connect() as conn:
                rows = conn.execute(select(schema.accounts).order_by(a.id)).mappings().all()
        except SQLAlchemyError:
            raise LedgerError("database error while reading accounts") from None
        return [
            Account(
                id=r[a.id],
                source_id=r[a.source_id],
                alias=r[a.alias],
                owner=r[a.owner],
                currency=r[a.currency],
                kind=r[a.kind],
            )
            for r in rows
        ]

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

        Raises:
            LedgerError: On a database error.
        """
        p = schema.positions.c
        newest = schema.positions.alias("newest")
        latest = select(func.max(newest.c.as_of)).where(newest.c.account_id == p.account_id)
        if as_of is not None:
            latest = latest.where(newest.c.as_of <= as_of.isoformat())
        stmt = select(schema.positions).where(p.as_of == latest.scalar_subquery())
        if account_id is not None:
            stmt = stmt.where(p.account_id == account_id)
        stmt = stmt.order_by(p.account_id, p.as_of, p.symbol, p.currency)
        try:
            with self._engine.connect() as conn:
                rows = conn.execute(stmt).mappings().all()
        except SQLAlchemyError:
            raise LedgerError("database error while reading positions") from None
        return [
            PositionSnapshot(
                account_id=r[p.account_id],
                as_of=date.fromisoformat(r[p.as_of]),
                instrument=Instrument(
                    symbol=r[p.symbol],
                    isin=r[p.isin],
                    asset_class=AssetClass(r[p.asset_class]),
                    currency=r[p.currency],
                ),
                quantity=r[p.quantity],
                price=Money(r[p.price], r[p.price_currency]),
                market_value=Money(r[p.market_value], r[p.market_value_currency]),
                cost_basis=_money_or_none(r[p.cost_basis], r[p.cost_basis_currency]),
                batch_id=r[p.batch_id],
            )
            for r in rows
        ]
