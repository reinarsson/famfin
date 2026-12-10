"""Money value object: an immutable amount paired with an ISO 4217 currency code."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Money:
    """An immutable amount of money in a specific currency.

    Args:
        amount: The monetary amount as a Decimal. Never use float.
        currency: ISO 4217 currency code, e.g. "CHF" or "USD".
    """

    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        """Validate that amount is Decimal and currency is a non-empty string."""
        if not isinstance(self.amount, Decimal):
            raise TypeError(f"amount must be Decimal, got {type(self.amount).__name__}")
        if not self.currency:
            raise ValueError("currency must not be empty")
