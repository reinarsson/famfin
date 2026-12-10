"""Transaction fingerprints: the stable deduplication key of a transaction."""

from __future__ import annotations

import hashlib
from datetime import date

from famfin.domain.money import Money


def normalize_description(text: str) -> str:
    """Normalize a description for fingerprinting: casefold, collapse whitespace, strip.

    Args:
        text: Raw description from an export.
    """
    return " ".join(text.casefold().split())


def fingerprint(
    account_id: str,
    booking_date: date,
    amount: Money,
    description: str,
    occurrence: int = 0,
) -> str:
    """Return the stable SHA-256 hex fingerprint of a transaction.

    The amount is normalized so ``45.50`` and ``45.5`` agree. *occurrence* distinguishes genuine
    same-day duplicates (0 for the first, 1 for the second, ...).

    Args:
        account_id: Id of the owning account.
        booking_date: Booking date.
        amount: Signed amount with currency.
        description: Description; normalized here.
        occurrence: Zero-based counter among identical transactions of the same day.

    Returns:
        64 lowercase hexadecimal characters.
    """
    parts = (
        account_id,
        booking_date.isoformat(),
        format(amount.amount.normalize(), "f"),
        amount.currency,
        normalize_description(description),
        str(occurrence),
    )
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
