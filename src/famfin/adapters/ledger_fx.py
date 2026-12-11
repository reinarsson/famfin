from __future__ import annotations

from datetime import date
from decimal import Context, Decimal

from famfin.domain.model import FxQuote
from famfin.ports import RateLookup

# Fixed precision keeps inverse rates deterministic whatever the global Decimal context is.
INVERSE_PRECISION = 28
_INVERSE_CONTEXT = Context(prec=INVERSE_PRECISION)


# Direct and inverted reverse rates only, no cross rates; see docs/SPEC.md "Currency conversion".
class LedgerFxRates:
    def __init__(self, rates: RateLookup) -> None:
        self._rates = rates

    def rate(self, from_currency: str, to_currency: str, as_of: date) -> FxQuote | None:
        if from_currency == to_currency:
            return FxQuote(Decimal(1), as_of)
        direct = self._rates.latest_rate(from_currency, to_currency, as_of)
        reverse = self._rates.latest_rate(to_currency, from_currency, as_of)
        direct_quote = None if direct is None else FxQuote(direct.rate, direct.as_of)
        reverse_quote = (
            None
            if reverse is None
            else FxQuote(_INVERSE_CONTEXT.divide(Decimal(1), reverse.rate), reverse.as_of)
        )
        if direct_quote is None:
            return reverse_quote
        if reverse_quote is not None and reverse_quote.as_of > direct_quote.as_of:
            return reverse_quote
        return direct_quote
