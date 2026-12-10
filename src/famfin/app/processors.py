"""Post-import processors: deduplication and future pipeline steps."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from famfin.domain.fingerprint import fingerprint, normalize_description
from famfin.domain.model import ImportBatch, Transaction
from famfin.ports import LedgerRepository


class Deduplicator:
    """Removes duplicate transactions using the fingerprint field.

    Duplicates are identified by (account_id, booking_date, amount, normalised description)
    plus an occurrence counter for genuine same-day identical transactions.
    """

    def deduplicate(
        self,
        transactions: list[Transaction],
        ledger: LedgerRepository,
        batch: ImportBatch,
    ) -> list[Transaction]:
        """Return *transactions* with fingerprint and id set and stored ones removed.

        Identical transactions of one day get occurrence counters 0, 1, ... in file order, so
        genuine same-day duplicates are kept while an overlapping export is dropped.

        Args:
            transactions: Candidate transactions from the current import.
            ledger: Repository to check for existing fingerprints.
            batch: The current import batch (its id is stamped on kept rows).

        Returns:
            The new transactions in file order, with ``fingerprint``, ``id`` and ``batch_id`` set.
        """
        seen: Counter[tuple[str, str, str, str, str]] = Counter()
        existing: dict[str, set[str]] = {}
        kept: list[Transaction] = []
        for tx in transactions:
            key = (
                tx.account_id,
                tx.booking_date.isoformat(),
                format(tx.amount.amount.normalize(), "f"),
                tx.amount.currency,
                normalize_description(tx.description),
            )
            occurrence = seen[key]
            seen[key] += 1
            fp = fingerprint(tx.account_id, tx.booking_date, tx.amount, tx.description, occurrence)
            if tx.account_id not in existing:
                existing[tx.account_id] = ledger.existing_fingerprints(tx.account_id)
            if fp in existing[tx.account_id]:
                continue
            kept.append(replace(tx, fingerprint=fp, id=fp, batch_id=batch.id))
        return kept
