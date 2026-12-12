from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from famfin.domain.model import (
    Account,
    AccountValuation,
    BalanceSnapshot,
    FxQuote,
    FxRate,
    ImportBatch,
    PositionSnapshot,
    SnapshotCoverage,
    SnapshotKind,
    Transaction,
)

if TYPE_CHECKING:
    from famfin.blueprints.model import Blueprint


class LedgerError(Exception): ...


@dataclass(frozen=True)
class SaveResult:
    transactions_inserted: int
    transactions_skipped: int


def skipped_warning(skipped: int) -> str:
    return f"{skipped} duplicate transaction(s) skipped"


@dataclass
class ParseResult:
    # Records carry per-file account keys; parsers leave id, fingerprint and batch_id empty.
    transactions: list[Transaction] = field(default_factory=list)
    balances: list[BalanceSnapshot] = field(default_factory=list)
    positions: list[PositionSnapshot] = field(default_factory=list)
    rates: list[FxRate] = field(default_factory=list)
    valuations: list[AccountValuation] = field(default_factory=list)
    period: tuple[date, date] | None = None
    # Raw identifiers per file key are never logged, printed or stored, only masked; see
    # docs/SPEC.md S5 and "Import flow".
    account_identifiers: dict[str, str] = field(default_factory=dict)
    account_aliases: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class InboxError(ValueError): ...


class FileStore(Protocol):
    """Filesystem operations for the famfin home inbox and archive."""

    def list_inbox(self) -> list[Path]: ...

    def archive(self, path: Path, source_id: str, year: int) -> Path: ...

    def sha256(self, path: Path) -> str: ...


class BlueprintStore(Protocol):
    """Read-only access to versioned blueprints from configured directories."""

    def list_blueprints(self) -> list[tuple[str, int]]: ...

    def load(self, blueprint_id: str, version: int) -> Blueprint: ...

    def newest(self, blueprint_id: str) -> Blueprint: ...

    def detect(self, path: Path) -> Blueprint | None: ...

    def detect_with_reason(self, path: Path) -> tuple[Blueprint | None, str]: ...


class Parser(Protocol):
    """Parses one file format into canonical domain records."""

    def can_parse(self, blueprint: Blueprint) -> bool: ...

    def parse(self, path: Path, blueprint: Blueprint) -> ParseResult: ...


class LedgerRepository(Protocol):
    """Persistence for all canonical domain records."""

    def save_batch(
        self,
        batch: ImportBatch,
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
        accounts: list[Account],
        *,
        rates: list[FxRate],
        coverage: list[SnapshotCoverage] | None = None,
        valuations: list[AccountValuation] | None = None,
    ) -> SaveResult: ...

    def batch_exists(self, file_sha256: str, blueprint_id: str, blueprint_version: int) -> bool: ...

    def list_batches(self) -> list[ImportBatch]: ...

    def get_positions(
        self,
        as_of: date | None = None,
        account_id: str | None = None,
    ) -> list[PositionSnapshot]: ...

    def get_balances(
        self,
        as_of: date | None = None,
        account_id: str | None = None,
    ) -> list[BalanceSnapshot]: ...

    def get_valuations(
        self,
        as_of: date | None = None,
        account_id: str | None = None,
    ) -> list[AccountValuation]: ...

    def get_coverage(
        self, as_of: date | None = None, kind: SnapshotKind | None = None
    ) -> list[SnapshotCoverage]: ...

    def snapshot_dates(self, start: date | None = None, end: date | None = None) -> list[date]: ...

    def latest_import_per_account(self) -> dict[str, datetime]: ...

    def accounts(self) -> list[Account]: ...

    def latest_rate(
        self, from_currency: str, to_currency: str, on_or_before: date
    ) -> FxRate | None: ...


class AccountResolver(Protocol):
    """Resolves raw account identifiers from an export to configured Accounts."""

    def candidate_sources(self, blueprint_id: str, declared_source: str | None) -> list[str]: ...

    def resolve(self, source_ids: Sequence[str], raw_identifier: str) -> Account | None: ...

    def resolve_alias(self, source_ids: Sequence[str], alias: str) -> Account | None: ...


class RateLookup(Protocol):
    """The one ledger query that currency conversion needs."""

    def latest_rate(
        self, from_currency: str, to_currency: str, on_or_before: date
    ) -> FxRate | None: ...


class FxRates(Protocol):
    """Access to historical foreign-exchange rates."""

    def rate(self, from_currency: str, to_currency: str, as_of: date) -> FxQuote | None: ...


class Clock(Protocol):
    """Source of today's date, injected so reports are testable."""

    def today(self) -> date: ...
