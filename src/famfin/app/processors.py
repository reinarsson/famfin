from __future__ import annotations

from collections import Counter
from dataclasses import replace

from famfin.domain.fingerprint import fingerprint, normalize_description
from famfin.domain.model import ImportBatch, Transaction


class Deduplicator:
    def deduplicate(self, transactions: list[Transaction], batch: ImportBatch) -> list[Transaction]:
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
            # Keeps genuine same-day duplicates apart; see docs/SPEC.md "Identity rules".
            occurrence = seen[key]
            seen[key] += 1
            fp = fingerprint(tx.account_id, tx.booking_date, tx.amount, tx.description, occurrence)
            stamped.append(replace(tx, fingerprint=fp, id=fp, batch_id=batch.id))
        return stamped
