"""ImportService: orchestrates the full import pipeline for one file."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from famfin.app.processors import Deduplicator
from famfin.app.registry import ParserRegistry
from famfin.blueprints.canonical import mask
from famfin.blueprints.model import Blueprint
from famfin.domain.masking import mask_file_name
from famfin.domain.model import Account, BalanceSnapshot, ImportBatch, PositionSnapshot
from famfin.ports import (
    AccountResolver,
    BlueprintStore,
    FileStore,
    LedgerRepository,
    Parser,
    ParseResult,
)

Status = Literal["imported", "already_imported", "failed"]


@dataclass(frozen=True)
class ImportOutcome:
    """Result of importing one file.

    Args:
        file_name: The file name with digit runs masked (safe to print).
        status: ``imported``, ``already_imported`` or ``failed``.
        batch: The saved batch for ``imported``; None otherwise.
        reason: One-line explanation for ``already_imported`` and ``failed``; never values.
    """

    file_name: str
    status: Status
    batch: ImportBatch | None = None
    reason: str = ""


class _ImportFailure(Exception):
    """A file that cannot be imported; the message is a safe one-line reason."""


class ImportService:
    """Orchestrates detect → parse → validate → save → archive for one file.

    Args:
        file_store: Inbox and archive operations.
        blueprint_store: Blueprint detection and loading.
        parsers: Available parsers, keyed by blueprint kind.
        ledger: Persistence for domain records.
        resolver: Account identifier resolution.
    """

    def __init__(
        self,
        file_store: FileStore,
        blueprint_store: BlueprintStore,
        parsers: list[Parser],
        ledger: LedgerRepository,
        resolver: AccountResolver,
    ) -> None:
        """Wire up the import pipeline.

        Args:
            file_store: Inbox and archive operations.
            blueprint_store: Blueprint detection and loading.
            parsers: Available parsers, keyed by blueprint kind.
            ledger: Persistence for domain records.
            resolver: Account identifier resolution.
        """
        self._files = file_store
        self._blueprints = blueprint_store
        self._registry = ParserRegistry(parsers)
        self._ledger = ledger
        self._resolver = resolver
        self._dedup = Deduplicator()

    def import_file(self, path: Path, force_blueprint: str | None = None) -> ImportOutcome:
        """Import one file; a failure leaves it where it is.

        Steps: hash, detect (or use the forced ``id@version``), skip when already imported,
        parse and validate, resolve accounts, deduplicate, save in one transaction, archive.
        An already-imported file is reported and left untouched (not moved or deleted).

        Args:
            path: Path to the file to import.
            force_blueprint: Optional ``id@version`` string to override detection.

        Returns:
            The outcome; it never raises for an unimportable file, it reports ``failed``.
        """
        shown = mask_file_name(path.name)
        try:
            return self._import(path, shown, force_blueprint)
        except _ImportFailure as exc:
            return ImportOutcome(shown, "failed", reason=str(exc))
        except sqlite3.Error:
            return ImportOutcome(shown, "failed", reason="database error while saving")
        except OSError:
            return ImportOutcome(shown, "failed", reason="file could not be read or moved")

    def import_inbox(self) -> list[ImportOutcome]:
        """Import every file in the inbox and return one outcome per file, in order."""
        return [self.import_file(path) for path in self._files.list_inbox()]

    def _blueprint(self, path: Path, force: str | None) -> Blueprint:
        if force is not None:
            bp_id, sep, ver = force.partition("@")
            if not sep or not ver.isdigit():
                raise _ImportFailure("blueprint must be given as <id>@<version>")
            try:
                return self._blueprints.load(bp_id, int(ver))
            except KeyError:
                raise _ImportFailure(f"blueprint {bp_id}@{ver} not found") from None
        blueprint, reason = self._blueprints.detect_with_reason(path)
        if blueprint is None:
            raise _ImportFailure(reason)
        return blueprint

    def _parse(self, path: Path, blueprint: Blueprint) -> ParseResult:
        try:
            parser = self._registry.get(blueprint)
        except KeyError as exc:
            raise _ImportFailure(str(exc.args[0])) from None
        try:
            return parser.parse(path, blueprint)
        except ValueError as exc:
            raise _ImportFailure(str(exc)) from None

    def _accounts(self, source: str, result: ParseResult) -> dict[str, Account]:
        resolved: dict[str, Account] = {}
        for key, identifier in result.account_identifiers.items():
            account = self._resolver.resolve(source, identifier)
            if account is None:
                raise _ImportFailure(
                    f"account {mask(identifier)} matches no single configured account "
                    f"of source '{source}'"
                )
            resolved[key] = account
        for key, alias in result.account_aliases.items():
            account = self._resolver.resolve_alias(source, alias)
            if account is None:
                raise _ImportFailure(
                    f"fixed account alias '{alias}' matches no configured account "
                    f"of source '{source}'"
                )
            resolved[key] = account
        return resolved

    def _import(self, path: Path, shown: str, force: str | None) -> ImportOutcome:
        sha = self._files.sha256(path)
        blueprint = self._blueprint(path, force)
        if self._ledger.batch_exists(sha, blueprint.id, blueprint.version):
            return ImportOutcome(
                shown,
                "already_imported",
                reason=f"already imported with {blueprint.id}@{blueprint.version}",
            )
        source = blueprint.blueprint.source
        if not source:
            raise _ImportFailure(f"blueprint {blueprint.id}@{blueprint.version} declares no source")
        result = self._parse(path, blueprint)
        accounts = self._accounts(source, result)
        batch_id = uuid.uuid4().hex
        transactions = [
            replace(t, account_id=accounts[t.account_id].id, batch_id=batch_id)
            for t in result.transactions
        ]
        balances = [
            replace(b, account_id=accounts[b.account_id].id, batch_id=batch_id)
            for b in result.balances
        ]
        positions = [
            replace(p, account_id=accounts[p.account_id].id, batch_id=batch_id)
            for p in result.positions
        ]
        warnings = list(result.warnings)
        draft = ImportBatch(
            id=batch_id,
            file_sha256=sha,
            file_name=shown,
            blueprint_id=blueprint.id,
            blueprint_version=blueprint.version,
            imported_at=datetime.now(UTC),
        )
        kept = self._dedup.deduplicate(transactions, self._ledger, draft)
        if len(kept) < len(transactions):
            warnings.append(f"{len(transactions) - len(kept)} duplicate transaction(s) skipped")
        batch = replace(
            draft,
            counts={
                "transactions": len(kept),
                "balances": len(balances),
                "positions": len(positions),
            },
            warnings=tuple(warnings),
        )
        used = {a.id: a for a in accounts.values()}
        self._ledger.save_batch(batch, kept, balances, positions, list(used.values()))
        year = _record_year([t.booking_date for t in transactions], balances, positions, batch)
        self._files.archive(path, source, year)
        return ImportOutcome(shown, "imported", batch=batch)


def _record_year(
    booking_dates: list[date],
    balances: list[BalanceSnapshot],
    positions: list[PositionSnapshot],
    batch: ImportBatch,
) -> int:
    """Year of the latest record date in the file, or of the import when it has none."""
    dates = [*booking_dates, *(b.as_of for b in balances), *(p.as_of for p in positions)]
    return max(dates).year if dates else batch.imported_at.year
