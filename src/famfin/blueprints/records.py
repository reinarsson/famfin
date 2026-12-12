from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from famfin.blueprints.model import (
    DATE_FIELDS,
    DECIMAL_FIELDS,
    REQUIRED_FIELDS,
    FieldMapping,
    RecordType,
)
from famfin.domain.model import (
    AccountValuation,
    AssetClass,
    BalanceSnapshot,
    FxRate,
    Instrument,
    PositionSnapshot,
    Transaction,
)
from famfin.domain.money import Money

ISO_CURRENCY = re.compile(r"[A-Z]{3}")


# The message never contains the offending value. See docs/SPEC.md S5.
class FieldError(ValueError): ...


def clean(mapping: FieldMapping, raw: str | None) -> str | None:
    if raw is not None:
        for old, new in (mapping.replace or {}).items():
            raw = raw.replace(old, new)
    if (raw is None or raw.strip() == "") and mapping.default is not None:
        raw = mapping.default
    return raw


def parse_decimal(
    text: str, decimal_separator: str = ".", thousands_separator: str = ""
) -> Decimal:
    cleaned = text.strip().replace("\u00a0", "").replace(" ", "")
    if thousands_separator:
        cleaned = cleaned.replace(thousands_separator, "")
    if decimal_separator != ".":
        cleaned = cleaned.replace(decimal_separator, ".")
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        raise FieldError("not a valid number") from None
    if not number.is_finite():
        raise FieldError("not a valid number")
    return number


def parse_date(text: str, date_format: str | None) -> date:
    try:
        if date_format is None:
            return date.fromisoformat(text.strip())
        return datetime.strptime(text.strip(), date_format).date()
    except ValueError:
        raise FieldError("not a valid date for the configured format") from None


def convert(
    field_name: str,
    mapping: FieldMapping,
    raw: str | None,
    *,
    date_format: str | None = None,
    decimal_separator: str = ".",
    thousands_separator: str = "",
) -> date | Decimal | str | None:
    typed = field_name in DATE_FIELDS or field_name in DECIMAL_FIELDS
    empty = raw is None or raw.strip() == ""
    if empty:
        if mapping.optional:
            return None
        if raw is None:
            raise FieldError("value is not present in the file")
        if typed:
            raise FieldError("value is empty")
        return ""
    assert raw is not None
    if field_name in DATE_FIELDS:
        return parse_date(raw, mapping.date_format or date_format)
    if field_name in DECIMAL_FIELDS:
        number = parse_decimal(raw, decimal_separator, thousands_separator)
        return -number if mapping.sign == "invert" else number
    return raw.strip() if mapping.strip else raw


class AccountKeys:
    def __init__(self, alias: str | None = None) -> None:
        self._alias = alias
        self._keys: dict[str, str] = {}

    def key_for(self, identifier: str) -> str:
        ident = "" if self._alias is not None else identifier
        if ident not in self._keys:
            self._keys[ident] = f"acct-{len(self._keys) + 1}"
        return self._keys[ident]

    def identifiers(self) -> dict[str, str]:
        if self._alias is not None:
            return {}
        return {key: ident for ident, key in self._keys.items()}

    def aliases(self) -> dict[str, str]:
        if self._alias is None:
            return {}
        return {key: self._alias for key in self._keys.values()}


def asset_class_or_none(text: Any) -> AssetClass | None:
    if not isinstance(text, str) or not text.strip():
        return None
    token = text.strip().upper()
    for member in AssetClass:
        if token in (member.value, member.name):
            return member
    return None


def asset_class(text: Any) -> AssetClass:
    return asset_class_or_none(text) or AssetClass.OTHER


def asset_class_warning(label: str, number: int, values: dict[str, Any]) -> str | None:
    if "asset_class" in values and asset_class_or_none(values["asset_class"]) is None:
        return (
            f"{label}: [positions] record {number}: field asset_class: "
            "empty or unknown, mapped to OTHER"
        )
    return None


def _currency(values: dict[str, Any]) -> str:
    cur = values.get("currency")
    if not isinstance(cur, str) or not cur.strip():
        raise FieldError("currency is empty")
    return cur.strip().upper()


def _text(values: dict[str, Any], name: str) -> str | None:
    val = values.get(name)
    return val if isinstance(val, str) and val != "" else None


def make_transaction(values: dict[str, Any], key: str) -> Transaction:
    currency = _currency(values)
    booking = values["booking_date"]
    original: Money | None = None
    if values.get("original_amount") is not None:
        orig_cur = _text(values, "original_currency")
        if orig_cur is None:
            raise FieldError("original_currency is empty while original_amount is set")
        original = Money(values["original_amount"], orig_cur.strip().upper())
    return Transaction(
        id="",
        account_id=key,
        booking_date=booking,
        value_date=values.get("value_date") or booking,
        amount=Money(values["amount"], currency),
        original_amount=original,
        description=_text(values, "description") or "",
        counterparty=_text(values, "counterparty"),
        reference=_text(values, "reference"),
        fingerprint="",
        category_id=None,
        transfer_id=None,
        batch_id="",
    )


def make_balance(values: dict[str, Any], key: str) -> BalanceSnapshot:
    return BalanceSnapshot(
        account_id=key,
        as_of=values["as_of"],
        balance=Money(values["balance"], _currency(values)),
        batch_id="",
    )


def make_position(values: dict[str, Any], key: str) -> PositionSnapshot:
    currency = _currency(values)
    cost = values.get("cost_basis")
    return PositionSnapshot(
        account_id=key,
        as_of=values["as_of"],
        instrument=Instrument(
            symbol=_text(values, "symbol") or "",
            isin=_text(values, "isin"),
            asset_class=asset_class(values.get("asset_class")),
            currency=currency,
        ),
        quantity=values["quantity"],
        price=Money(values["price"], currency),
        market_value=Money(values["market_value"], currency),
        cost_basis=Money(cost, currency) if cost is not None else None,
        batch_id="",
    )


def make_valuation(values: dict[str, Any], key: str) -> AccountValuation:
    currency = _currency(values)
    cost = values.get("cost")
    return AccountValuation(
        account_id=key,
        as_of=values["as_of"],
        total_value=Money(values["total_value"], currency),
        cost=Money(cost, currency) if cost is not None else None,
        batch_id="",
    )


def _rate_currency(values: dict[str, Any], name: str) -> str:
    text = values.get(name)
    code = text.strip() if isinstance(text, str) else ""
    # ASCII first: str.upper() maps some non-ASCII letters to ASCII ones.
    if not code.isascii() or not ISO_CURRENCY.fullmatch(code.upper()):
        raise FieldError(f"field {name}: not a 3-letter currency code")
    return code.upper()


def make_rate(values: dict[str, Any]) -> FxRate:
    rate = values["rate"]
    if rate <= 0:
        raise FieldError("field rate: must be greater than 0")
    from_currency = _rate_currency(values, "from_currency")
    to_currency = _rate_currency(values, "to_currency")
    if from_currency == to_currency:
        raise FieldError("field to_currency: must differ from from_currency")
    return FxRate(
        as_of=values["as_of"],
        from_currency=from_currency,
        to_currency=to_currency,
        rate=rate,
        batch_id="",
    )


def _check_required(record_type: RecordType, values: dict[str, Any]) -> None:
    for name in REQUIRED_FIELDS[record_type]:
        if values.get(name) is None:
            raise FieldError(f"field {name}: required value is missing")


def build_rate(values: dict[str, Any]) -> FxRate:
    _check_required("rates", values)
    return make_rate(values)


def build(
    record_type: Literal["transactions", "balances", "positions", "valuations"],
    values: dict[str, Any],
    key: str,
) -> Transaction | BalanceSnapshot | PositionSnapshot | AccountValuation:
    _check_required(record_type, values)
    match record_type:
        case "transactions":
            return make_transaction(values, key)
        case "balances":
            return make_balance(values, key)
        case "positions":
            return make_position(values, key)
        case "valuations":
            return make_valuation(values, key)
