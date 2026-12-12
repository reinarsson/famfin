from __future__ import annotations

from datetime import date, datetime, tzinfo
from decimal import ROUND_HALF_EVEN, Context, Decimal

from markupsafe import Markup, escape

THOUSANDS_FORMAT = ",f"
MONEY_PLACES = Decimal("0.01")
PERCENT_PLACES = Decimal("0.01")
PRICE_MIN_PLACES = 2
PRICE_MAX_PLACES = 6
PERCENT_FACTOR = Decimal(100)
EM_DASH = "—"
# Wide enough that quantize never overflows for any realistic amount.
_CONTEXT = Context(prec=60, rounding=ROUND_HALF_EVEN)


def quantize_half_even(value: Decimal, places: Decimal) -> Decimal:
    return value.quantize(places, rounding=ROUND_HALF_EVEN, context=_CONTEXT)


def _quantized(value: Decimal, places: Decimal) -> Decimal:
    quantized = quantize_half_even(value, places)
    # A tiny negative value rounds to -0.00; show it as 0.00.
    return abs(quantized) if quantized == 0 else quantized


def format_amount(value: Decimal) -> str:
    return format(_quantized(value, MONEY_PLACES), THOUSANDS_FORMAT)


def format_signed_amount(value: Decimal) -> str:
    text = format_amount(value)
    return f"+{text}" if value > 0 and not text.startswith("0.00") else text


def format_quantity(value: Decimal) -> str:
    plain = format(value.normalize(context=_CONTEXT), THOUSANDS_FORMAT)
    return "0" if plain in {"-0", "0"} else plain


def format_price(value: Decimal) -> str:
    places = Decimal(1).scaleb(-PRICE_MAX_PLACES)
    text = format(_quantized(value, places), THOUSANDS_FORMAT)
    whole, _, fraction = text.partition(".")
    fraction = fraction.rstrip("0").ljust(PRICE_MIN_PLACES, "0")
    return f"{whole}.{fraction}"


def format_percent(ratio: Decimal) -> str:
    return f"{format(_quantized(ratio * PERCENT_FACTOR, PERCENT_PLACES), THOUSANDS_FORMAT)}%"


def format_signed_percent(ratio: Decimal) -> str:
    text = format_percent(ratio)
    return f"+{text}" if ratio > 0 and not text.startswith("0.00") else text


def _missing(reason: str) -> Markup:
    return Markup('<span class="missing" title="{}">{}</span>').format(reason, EM_DASH)


def money_filter(value: Decimal | None, missing: str = "no value available") -> Markup | str:
    return _missing(missing) if value is None else format_amount(value)


def quantity_filter(value: Decimal | None) -> Markup | str:
    return _missing("no value available") if value is None else format_quantity(value)


def price_filter(value: Decimal | None) -> Markup | str:
    return _missing("no value available") if value is None else format_price(value)


def percent_filter(ratio: Decimal | None, missing: str = "no value available") -> Markup | str:
    return _missing(missing) if ratio is None else format_percent(ratio)


GAIN_POSITIVE_CLASS = "gain-pos"
GAIN_NEGATIVE_CLASS = "gain-neg"


# The sign is also in the text, so colour is never the only signal.
def gain_class_filter(value: Decimal | None) -> str:
    if value is None or value == 0:
        return ""
    return GAIN_POSITIVE_CLASS if value > 0 else GAIN_NEGATIVE_CLASS


def no_rate_filter(currency: str, base_currency: str) -> str:
    return f"no exchange rate {currency}/{base_currency}; not included"


# Local date, so a late-evening import is not reported a day early or late.
def age_filter(moment: datetime | None, today: date, zone: tzinfo | None = None) -> str:
    if moment is None:
        return "never imported"
    local_day = moment.astimezone(zone).date()
    days = (today - local_day).days
    if days <= 0:
        return "today"
    unit = "day" if days == 1 else "days"
    return f"{days} {unit} ago ({local_day.isoformat()})"


def label_filter(text: str) -> Markup:
    return Markup(escape(text.replace("_", " ")))
