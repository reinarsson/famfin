"""ImportService: orchestrates the full import pipeline for one file."""

from __future__ import annotations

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
from famfin.domain.model import Account, BalanceSnapshot, ImportBatch, PositionSnapshot, Transaction
from famfin.ports import (
    AccountResolver,
    BlueprintStore,
    FileStore,
    LedgerError,
    LedgerRepository,
    Parser,
    ParseResult,
    SaveResult,
    skipped_warning,
)

Status = Literal["imported", "already_imported", "failed"]


@dataclass(frozen=True)
class ImportOutcome:
    """Result of importing one file.

    Args:
        file_name: The file name with digit runs masked (safe to print).
        status: ``imported``, ``already_imported`` or ``failed``.
        batch: The saved batch for ``imported``; None otherwise.
        reason: One-line explanation for ``already_imported`` and ``failed``, or a warning for
            an ``imported`` file that could not be archived; never values.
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
        parse and validate, resolve accounts, fingerprint, save in one transaction, archive.
        An already-imported file is reported and left untouched (not moved or deleted). A file
        saved but not movable to the archive is still ``imported``, with a warning.

        Args:
            path: Path to the file to import.
            force_blueprint: Optional ``id@version`` string to override detection.

        Returns:
            The outcome; it never raises for an unimportable file, it reports ``failed`` (an
            unexpected error is reported by its type name only).
        """
        shown = mask_file_name(path.name)
        try:
            return self._import(path, shown, force_blueprint)
        except _ImportFailure as exc:
            return ImportOutcome(shown, "failed", reason=str(exc))
        except LedgerError:
            return ImportOutcome(shown, "failed", reason="database error while saving")
        except OSError:
            return ImportOutcome(shown, "failed", reason="file could not be read")
        except Exception as exc:
            return ImportOutcome(shown, "failed", reason=f"unexpected error ({type(exc).__name__})")

    def import_inbox(self, force_blueprint: str | None = None) -> list[ImportOutcome]:
        """Import every file in the inbox and return one outcome per file, in order.

        Args:
            force_blueprint: Optional ``id@version`` applied to every file.
        """
        return [self.import_file(path, force_blueprint) for path in self._files.list_inbox()]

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

    def _accounts(self, sources: list[str], result: ParseResult) -> dict[str, Account]:
        where = "the sources listing this blueprint"
        resolved: dict[str, Account] = {}
        for key, identifier in result.account_identifiers.items():
            account = self._resolver.resolve(sources, identifier)
            if account is None:
                raise _ImportFailure(
                    f"account {mask(identifier)} matches no single configured account of {where}"
                )
            resolved[key] = account
        for key, alias in result.account_aliases.items():
            account = self._resolver.resolve_alias(sources, alias)
            if account is None:
                raise _ImportFailure(
                    f"fixed account alias '{alias}' matches no single configured account of {where}"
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
        sources = self._resolver.candidate_sources(blueprint.id, blueprint.blueprint.source)
        if not sources:
            raise _ImportFailure(f"no configured source lists blueprint {blueprint.id}")
        result = self._parse(path, blueprint)
        accounts = self._accounts(sources, result)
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
        _reject_duplicate_snapshots(balances, positions)
        pending, stamped = self._build_batch(
            batch_id, sha, shown, blueprint, result.warnings, transactions, balances, positions
        )
        used = {a.id: a for a in accounts.values()}
        saved = self._ledger.save_batch(pending, stamped, balances, positions, list(used.values()))
        batch = _with_saved_counts(pending, saved)
        source_id = next((accounts[k].source_id for k in sorted(accounts)), sources[0])
        year = _record_year([t.booking_date for t in transactions], balances, positions, batch)
        return self._archive(path, shown, batch, source_id, year)

    def _build_batch(
        self,
        batch_id: str,
        sha: str,
        shown: str,
        blueprint: Blueprint,
        parse_warnings: list[str],
        transactions: list[Transaction],
        balances: list[BalanceSnapshot],
        positions: list[PositionSnapshot],
    ) -> tuple[ImportBatch, list[Transaction]]:
        """Fingerprint the transactions and build the pending batch record.

        The counts and warnings are provisional: the ledger corrects the transaction count and
        reports skipped duplicates once it has inserted the rows.
        """
        pending = ImportBatch(
            id=batch_id,
            file_sha256=sha,
            file_name=shown,
            blueprint_id=blueprint.id,
            blueprint_version=blueprint.version,
            imported_at=datetime.now(UTC),
        )
        stamped = self._dedup.deduplicate(transactions, pending)
        counts = {
            "transactions": len(stamped),
            "balances": len(balances),
            "positions": len(positions),
        }
        return replace(pending, counts=counts, warnings=tuple(parse_warnings)), stamped

    def _archive(
        self, path: Path, shown: str, batch: ImportBatch, source_id: str, year: int
    ) -> ImportOutcome:
        """Archive a saved file; a failure is a warning because the batch is already committed."""
        try:
            self._files.archive(path, source_id, year)
        except OSError:
            return ImportOutcome(
                shown,
                "imported",
                batch=batch,
                reason="saved, but could not be moved to the archive; move it manually",
            )
        return ImportOutcome(shown, "imported", batch=batch)


def _with_saved_counts(batch: ImportBatch, saved: SaveResult) -> ImportBatch:
    """Return *batch* as the ledger stored it: inserted count and skipped-duplicate warning."""
    warnings = batch.warnings
    if saved.transactions_skipped:
        warnings = (*warnings, skipped_warning(saved.transactions_skipped))
    counts = {**batch.counts, "transactions": saved.transactions_inserted}
    return replace(batch, counts=counts, warnings=warnings)


def _reject_duplicate_snapshots(
    balances: list[BalanceSnapshot], positions: list[PositionSnapshot]
) -> None:
    """Fail on rows that share a snapshot key; lots are never merged.

    Raises:
        _ImportFailure: Naming the record type, date and symbol or currency (no amounts).
    """
    seen_positions: set[tuple[str, date, str, str, str | None]] = set()
    for p in positions:
        pos_key = (
            p.account_id,
            p.as_of,
            p.instrument.symbol,
            p.instrument.currency,
            p.instrument.isin,
        )
        if pos_key in seen_positions:
            raise _ImportFailure(
                f"duplicate position rows for {p.instrument.symbol} ({p.instrument.currency}) "
                f"as of {p.as_of.isoformat()}; rows with the same key are not merged"
            )
        seen_positions.add(pos_key)
    seen_balances: set[tuple[str, date, str]] = set()
    for b in balances:
        bal_key = (b.account_id, b.as_of, b.balance.currency)
        if bal_key in seen_balances:
            raise _ImportFailure(
                f"duplicate balance rows in {b.balance.currency} as of {b.as_of.isoformat()}; "
                "rows with the same key are not merged"
            )
        seen_balances.add(bal_key)


def _record_year(
    booking_dates: list[date],
    balances: list[BalanceSnapshot],
    positions: list[PositionSnapshot],
    batch: ImportBatch,
) -> int:
    """Year of the latest record date in the file, or of the import when it has none."""
    dates = [*booking_dates, *(b.as_of for b in balances), *(p.as_of for p in positions)]
    return max(dates).year if dates else batch.imported_at.year
