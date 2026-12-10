"""Ports: Protocol interfaces that define the boundary between domain and adapters."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from famfin.domain.model import Account, BalanceSnapshot, ImportBatch, PositionSnapshot, Transaction

if TYPE_CHECKING:
    from famfin.blueprints.model import Blueprint


class LedgerError(Exception):
    """A ledger repository operation failed (for example a database error)."""


@dataclass(frozen=True)
class SaveResult:
    """What ``LedgerRepository.save_batch`` actually wrote, counted by the database.

    Args:
        transactions_inserted: Transaction rows newly stored.
        transactions_skipped: Transaction rows ignored because their fingerprint was stored.
    """

    transactions_inserted: int
    transactions_skipped: int


def skipped_warning(skipped: int) -> str:
    """Return the batch warning that reports *skipped* duplicate transactions.

    Args:
        skipped: Number of transactions skipped as already stored (must be positive).
    """
    return f"{skipped} duplicate transaction(s) skipped"


@dataclass
class ParseResult:
    """Output of a Parser.parse call: the records extracted from one file.

    A file may hold several accounts. Records carry a per-file account key in ``account_id``
    (``"acct-1"``, ``"acct-2"``, in order of first appearance); the import service resolves each
    key to a configured Account and rebuilds the records with the real account id. Parsers leave
    ``id``, ``fingerprint`` and ``batch_id`` as empty strings.

    Args:
        transactions: Transaction rows, in file order.
        balances: Balance snapshots.
        positions: Position snapshots.
        account_identifiers: Per-file account key -> raw identifier read from the file (matched
            by suffix against the configured ``match``). Never persist, log or print unmasked.
        account_aliases: Per-file account key -> fixed alias, for blueprints whose ``[account]``
            declares ``alias`` (the export is always one account). A key appears in exactly one
            of ``account_identifiers`` and ``account_aliases``.
        warnings: Non-fatal issues found during parsing.
    """

    transactions: list[Transaction] = field(default_factory=list)
    balances: list[BalanceSnapshot] = field(default_factory=list)
    positions: list[PositionSnapshot] = field(default_factory=list)
    account_identifiers: dict[str, str] = field(default_factory=dict)
    account_aliases: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class FileStore(Protocol):
    """Filesystem operations for the famfin home inbox and archive."""

    def list_inbox(self) -> list[Path]:
        """Return all files currently in the inbox."""
        ...

    def archive(self, path: Path, source_id: str, year: int) -> Path:
        """Move *path* to archive/<source_id>/<year>/ and return the new location."""
        ...

    def sha256(self, path: Path) -> str:
        """Return the hex SHA-256 digest of *path*."""
        ...


class BlueprintStore(Protocol):
    """Read-only access to versioned blueprints from configured directories."""

    def list_blueprints(self) -> list[tuple[str, int]]:
        """Return (blueprint_id, version) pairs for all loaded blueprints."""
        ...

    def load(self, blueprint_id: str, version: int) -> Blueprint:
        """Load a specific blueprint by id and version.

        Raises:
            KeyError: If no blueprint with that id and version is found.
        """
        ...

    def newest(self, blueprint_id: str) -> Blueprint:
        """Return the highest version of *blueprint_id*.

        Raises:
            KeyError: If no version of the id exists.
        """
        ...

    def detect(self, path: Path) -> Blueprint | None:
        """Return the newest matching blueprint for *path*, or None if no match."""
        ...

    def detect_with_reason(self, path: Path) -> tuple[Blueprint | None, str]:
        """Return ``(blueprint, "")`` on a match, else ``(None, reason)`` (no file content)."""
        ...


class Parser(Protocol):
    """Parses one file format into canonical domain records."""

    def can_parse(self, blueprint: Blueprint) -> bool:
        """Return True if this parser handles the given blueprint's kind."""
        ...

    def parse(self, path: Path, blueprint: Blueprint) -> ParseResult:
        """Parse *path* according to *blueprint* and return the extracted records.

        Raises:
            ValueError: If the file fails blueprint validation rules.
        """
        ...


class LedgerRepository(Protocol):
    """Persistence for all canonical domain records."""

    def save_batch(
        self,
        batch: ImportBatch,
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
        accounts: list[Account],
    ) -> SaveResult:
        """Persist a complete import batch atomically.

        Inserts transactions with ``ON CONFLICT (fingerprint) DO NOTHING`` and counts the
        inserted and skipped rows in the database; the stored batch row gets
        ``counts["transactions"]`` set to the inserted count and, when rows were skipped, the
        ``skipped_warning`` appended to its warnings. Replaces the balance and position
        snapshots of every (account, as_of) in the batch.

        Returns:
            The inserted and skipped transaction counts.
        """
        ...

    def batch_exists(self, file_sha256: str, blueprint_id: str, blueprint_version: int) -> bool:
        """Return True if this exact (file, blueprint, version) has already been imported."""
        ...

    def list_batches(self) -> list[ImportBatch]:
        """Return all import batches, newest first."""
        ...

    def get_positions(
        self,
        as_of: date | None = None,
        account_id: str | None = None,
    ) -> list[PositionSnapshot]:
        """Return position snapshots.

        Per account, the latest snapshot with ``as_of`` on or before *as_of*; the latest overall
        when *as_of* is None.
        """
        ...

    def accounts(self) -> list[Account]:
        """Return all accounts stored so far."""
        ...


class AccountResolver(Protocol):
    """Resolves raw account identifiers from an export to configured Accounts."""

    def candidate_sources(self, blueprint_id: str, declared_source: str | None) -> list[str]:
        """Return the source ids a file read with *blueprint_id* may belong to.

        These are the configured sources listing the blueprint id; when *declared_source* is
        among them, only that one.
        """
        ...

    def resolve(self, source_ids: Sequence[str], raw_identifier: str) -> Account | None:
        """Return the single Account of *source_ids* whose match suffix ends *raw_identifier*.

        None when nothing matches or several accounts match.
        """
        ...

    def resolve_alias(self, source_ids: Sequence[str], alias: str) -> Account | None:
        """Return the single Account of *source_ids* with the fixed *alias*, or None."""
        ...


class FxRates(Protocol):
    """Access to historical foreign-exchange rates."""

    def rate(self, from_currency: str, to_currency: str, as_of: date) -> Decimal | None:
        """Return the exchange rate from *from_currency* to *to_currency* on *as_of*, or None."""
        ...
