from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from famfin.app.processors import Deduplicator
from famfin.app.registry import ParserRegistry
from famfin.blueprints.canonical import mask
from famfin.blueprints.model import Blueprint
from famfin.domain.masking import mask_file_name
from famfin.domain.model import (
    Account,
    AccountValuation,
    BalanceSnapshot,
    FxRate,
    ImportBatch,
    PositionSnapshot,
    SnapshotCoverage,
    SnapshotKind,
    Transaction,
)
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
    file_name: str
    status: Status
    batch: ImportBatch | None = None
    reason: str = ""


# Reasons never carry cell values or raw identifiers; see docs/SPEC.md "Import flow".
class _ImportFailure(Exception): ...


class ImportService:
    def __init__(
        self,
        file_store: FileStore,
        blueprint_store: BlueprintStore,
        parsers: list[Parser],
        ledger: LedgerRepository,
        resolver: AccountResolver,
    ) -> None:
        self._files = file_store
        self._blueprints = blueprint_store
        self._registry = ParserRegistry(parsers)
        self._ledger = ledger
        self._resolver = resolver
        self._dedup = Deduplicator()

    def import_file(self, path: Path, force_blueprint: str | None = None) -> ImportOutcome:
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
        valuations = [
            replace(v, account_id=accounts[v.account_id].id, batch_id=batch_id)
            for v in result.valuations
        ]
        _reject_duplicate_snapshots(balances, positions, valuations)
        source_id = _archive_source(accounts, blueprint.blueprint.source, sources)
        rates = _collapse_rates([replace(r, batch_id=batch_id) for r in result.rates])
        pending, stamped = self._build_batch(
            batch_id,
            sha,
            shown,
            blueprint,
            result.warnings,
            transactions,
            balances,
            positions,
            rates,
            valuations,
            result.period,
        )
        used = {a.id: a for a in accounts.values()}
        coverage = _snapshot_coverage(
            balances, positions, set(blueprint.blueprint.produces), batch_id, valuations
        )
        saved = self._ledger.save_batch(
            pending,
            stamped,
            balances,
            positions,
            list(used.values()),
            rates=rates,
            coverage=coverage,
            valuations=valuations,
        )
        batch = _with_saved_counts(pending, saved)
        year = _record_year(
            [t.booking_date for t in transactions], balances, positions, rates, valuations, batch
        )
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
        rates: list[FxRate],
        valuations: list[AccountValuation],
        period: tuple[date, date] | None,
    ) -> tuple[ImportBatch, list[Transaction]]:
        pending = ImportBatch(
            id=batch_id,
            file_sha256=sha,
            file_name=shown,
            blueprint_id=blueprint.id,
            blueprint_version=blueprint.version,
            imported_at=datetime.now(UTC),
            period=period,
        )
        stamped = self._dedup.deduplicate(transactions, pending)
        counts = {
            "transactions": len(stamped),
            "balances": len(balances),
            "positions": len(positions),
            # Rates are upserted, so every collapsed row is written (inserted or updated).
            "rates": len(rates),
            "valuations": len(valuations),
        }
        return replace(pending, counts=counts, warnings=tuple(parse_warnings)), stamped

    # The batch is already committed, so a move failure only warns; see docs/SPEC.md "Import flow".
    def _archive(
        self, path: Path, shown: str, batch: ImportBatch, source_id: str, year: int
    ) -> ImportOutcome:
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
    warnings = batch.warnings
    if saved.transactions_skipped:
        warnings = (*warnings, skipped_warning(saved.transactions_skipped))
    counts = {**batch.counts, "transactions": saved.transactions_inserted}
    return replace(batch, counts=counts, warnings=warnings)


# A file with an account's balances but no positions records an empty positions snapshot at the
# newest date it has for that account (and the reverse, and likewise for valuations); see
# docs/SPEC.md "Identity rules".
def _snapshot_coverage(
    balances: list[BalanceSnapshot],
    positions: list[PositionSnapshot],
    produced: set[str],
    batch_id: str,
    valuations: list[AccountValuation] | None = None,
) -> list[SnapshotCoverage]:
    dates: dict[SnapshotKind, dict[str, set[date]]] = {
        kind: defaultdict(set) for kind in SnapshotKind
    }
    for b in balances:
        dates[SnapshotKind.BALANCES][b.account_id].add(b.as_of)
    for p in positions:
        dates[SnapshotKind.POSITIONS][p.account_id].add(p.as_of)
    for v in valuations or []:
        dates[SnapshotKind.VALUATIONS][v.account_id].add(v.as_of)
    account_ids = {account_id for by_account in dates.values() for account_id in by_account}
    covered: list[SnapshotCoverage] = []
    for kind in SnapshotKind:
        if kind.value not in produced:
            continue
        for account_id in sorted(account_ids):
            own = dates[kind][account_id]
            if not own:
                own = {
                    max(d for by_account in dates.values() for d in by_account.get(account_id, ()))
                }
            covered.extend(SnapshotCoverage(account_id, kind, day, batch_id) for day in sorted(own))
    return covered


# Lots are never merged and reasons omit amounts; see docs/SPEC.md "Import flow".
def _reject_duplicate_snapshots(
    balances: list[BalanceSnapshot],
    positions: list[PositionSnapshot],
    valuations: list[AccountValuation],
) -> None:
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
    seen_valuations: set[tuple[str, date]] = set()
    for v in valuations:
        if (v.account_id, v.as_of) in seen_valuations:
            raise _ImportFailure(
                f"duplicate valuation rows as of {v.as_of.isoformat()}; "
                "rows with the same key are not merged"
            )
        seen_valuations.add((v.account_id, v.as_of))


# A file without accounts (rates only) is archived under the declared source, else the only
# candidate; see docs/SPEC.md "Import flow".
def _archive_source(
    accounts: dict[str, Account], declared: str | None, candidates: list[str]
) -> str:
    if accounts:
        return accounts[min(accounts)].source_id
    if declared in candidates:
        return str(declared)
    if len(candidates) == 1:
        return candidates[0]
    raise _ImportFailure("no account in the file and several sources list this blueprint")


# Reasons name the pair and date, never the rate; see docs/SPEC.md "Identity rules".
def _collapse_rates(rates: list[FxRate]) -> list[FxRate]:
    kept: dict[tuple[date, str, str], FxRate] = {}
    for r in rates:
        key = (r.as_of, r.from_currency, r.to_currency)
        earlier = kept.get(key)
        if earlier is None:
            kept[key] = r
        elif earlier.rate != r.rate:
            raise _ImportFailure(
                f"conflicting rates for {r.from_currency}/{r.to_currency} as of "
                f"{r.as_of.isoformat()}"
            )
    return list(kept.values())


def _record_year(
    booking_dates: list[date],
    balances: list[BalanceSnapshot],
    positions: list[PositionSnapshot],
    rates: list[FxRate],
    valuations: list[AccountValuation],
    batch: ImportBatch,
) -> int:
    dates = [
        *booking_dates,
        *(b.as_of for b in balances),
        *(p.as_of for p in positions),
        *(r.as_of for r in rates),
        *(v.as_of for v in valuations),
    ]
    return max(dates).year if dates else batch.imported_at.year
