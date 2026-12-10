"""Ports: Protocol interfaces that define the boundary between domain and adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from famfin.domain.model import Account, BalanceSnapshot, ImportBatch, PositionSnapshot, Transaction

if TYPE_CHECKING:
    from famfin.blueprints.model import Blueprint


@dataclass
class ParseResult:
    """Output of a Parser.parse call: the records extracted from one file.

    Args:
        transactions: Transaction rows, in file order.
        balances: Balance snapshots.
        positions: Position snapshots.
        account_identifier: Raw identifier string from the file (matched by suffix in config).
        warnings: Non-fatal issues found during parsing.
    """

    transactions: list[Transaction] = field(default_factory=list)
    balances: list[BalanceSnapshot] = field(default_factory=list)
    positions: list[PositionSnapshot] = field(default_factory=list)
    account_identifier: str = ""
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

    def detect(self, path: Path) -> Blueprint | None:
        """Return the newest matching blueprint for *path*, or None if no match."""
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
    ) -> None:
        """Persist a complete import batch atomically.

        Skips duplicate transactions by fingerprint.
        Replaces balance/position snapshots by their identity key.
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
        """Return position snapshots; the latest as_of per account when *as_of* is None."""
        ...

    def accounts(self) -> list[Account]:
        """Return all accounts stored so far."""
        ...

    def existing_fingerprints(self, account_id: str) -> set[str]:
        """Return the fingerprints of all stored transactions of *account_id*."""
        ...


class AccountResolver(Protocol):
    """Resolves a raw account identifier from an export to a configured Account."""

    def resolve(self, source_id: str, raw_identifier: str) -> Account | None:
        """Return the Account whose match suffix is a suffix of *raw_identifier*, or None."""
        ...


class FxRates(Protocol):
    """Access to historical foreign-exchange rates."""

    def rate(self, from_currency: str, to_currency: str, as_of: date) -> Decimal | None:
        """Return the exchange rate from *from_currency* to *to_currency* on *as_of*, or None."""
        ...
