"""Post-import processors: fingerprinting and future pipeline steps."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from famfin.domain.fingerprint import fingerprint, normalize_description
from famfin.domain.model import ImportBatch, Transaction


class Deduplicator:
    """Assigns fingerprints and ids to transactions.

    A fingerprint is (account_id, booking_date, amount, normalised description) plus an
    occurrence counter, so genuine same-day identical transactions of one file stay distinct.
    Skipping transactions already stored is the ledger's job (``ON CONFLICT DO NOTHING``).
    """

    def deduplicate(self, transactions: list[Transaction], batch: ImportBatch) -> list[Transaction]:
        """Return *transactions* with ``fingerprint``, ``id`` and ``batch_id`` set.

        Identical transactions of one day get occurrence counters 0, 1, ... in file order. No row
        is dropped here.

        Args:
            transactions: Transactions from the current import.
            batch: The current import batch (its id is stamped on every row).

        Returns:
            The transactions in file order, stamped.
        """
        seen: Counter[tuple[str, str, str, str, str]] = Counter()
        stamped: list[Transaction] = []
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
            stamped.append(replace(tx, fingerprint=fp, id=fp, batch_id=batch.id))
        return stamped
