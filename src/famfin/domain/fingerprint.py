from __future__ import annotations

import hashlib
from datetime import date

from famfin.domain.money import Money


def normalize_description(text: str) -> str:
    return " ".join(text.casefold().split())


def fingerprint(
    account_id: str,
    booking_date: date,
    amount: Money,
    description: str,
    occurrence: int = 0,
) -> str:
    parts = (
        account_id,
        booking_date.isoformat(),
        format(amount.amount.normalize(), "f"),
        amount.currency,
        normalize_description(description),
        str(occurrence),
    )
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
