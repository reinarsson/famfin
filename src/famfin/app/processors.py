"""Post-import processors: deduplication and future pipeline steps."""

from __future__ import annotations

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
        """Return *transactions* with already-imported duplicates removed.

        Args:
            transactions: Candidate transactions from the current import.
            ledger: Repository to check for existing fingerprints.
            batch: The current import batch (for logging).
        """
        raise NotImplementedError
