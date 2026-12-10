"""SQLite LedgerRepository adapter."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from famfin.domain.model import Account, BalanceSnapshot, ImportBatch, PositionSnapshot, Transaction


class SqliteLedgerRepository:
    """LedgerRepository backed by a SQLite database in the famfin home.

    Args:
        db_path: Path to the SQLite database file.
    """

    def __init__(self, db_path: Path) -> None:
        """Open (or create) the SQLite database at *db_path*.

        Args:
            db_path: Path to the ``famfin.db`` file.
        """
        raise NotImplementedError

    def save_batch(
        self,
        batch: ImportBatch,
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
        accounts: list[Account],
    ) -> None:
        """Persist a complete import batch atomically.

        Args:
            batch: The import batch record.
            transactions: Transaction rows to insert (duplicates skipped by fingerprint).
            balances: Balance snapshots to upsert by (account_id, as_of).
            positions: Position snapshots to upsert by (account_id, as_of, instrument).
            accounts: Accounts referenced in this batch (upserted by id).
        """
        raise NotImplementedError

    def batch_exists(self, file_sha256: str, blueprint_id: str, blueprint_version: int) -> bool:
        """Return True if this exact (file, blueprint, version) has been imported.

        Args:
            file_sha256: SHA-256 hex digest of the file.
            blueprint_id: Blueprint format id.
            blueprint_version: Blueprint version number.
        """
        raise NotImplementedError

    def list_batches(self) -> list[ImportBatch]:
        """Return all import batches, newest first."""
        raise NotImplementedError

    def get_positions(
        self,
        as_of: date | None = None,
        account_id: str | None = None,
    ) -> list[PositionSnapshot]:
        """Return position snapshots, optionally filtered.

        Args:
            as_of: Restrict to this date (latest available if None).
            account_id: Restrict to this account id (all if None).
        """
        raise NotImplementedError
