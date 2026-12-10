"""Shared helpers for the interpreters: value conversion and canonical record construction.

Errors raised here are ``FieldError`` and never contain the offending value. Interpreters add the
blueprint, section, row/record number and field name.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from famfin.blueprints.model import (
    DATE_FIELDS,
    DECIMAL_FIELDS,
    REQUIRED_FIELDS,
    FieldMapping,
    RecordType,
)
from famfin.domain.model import (
    AssetClass,
    BalanceSnapshot,
    Instrument,
    PositionSnapshot,
    Transaction,
)
from famfin.domain.money import Money


class FieldError(ValueError):
    """A value could not be read; the message never contains the value."""


def clean(mapping: FieldMapping, raw: str | None) -> str | None:
    """Apply ``replace`` and ``default`` to a raw text value.

    Args:
        mapping: The field mapping.
        raw: Raw text, or None when the source is absent.

    Returns:
        The text after replacement, the default when it is empty, or None when absent.
    """
    if raw is not None:
        for old, new in (mapping.replace or {}).items():
            raw = raw.replace(old, new)
    if (raw is None or raw.strip() == "") and mapping.default is not None:
        raw = mapping.default
    return raw


def parse_decimal(
    text: str, decimal_separator: str = ".", thousands_separator: str = ""
) -> Decimal:
    """Parse a number with the given separators into a Decimal (never float).

    Raises:
        FieldError: If the text is not a finite number.
    """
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
    """Parse a date with *date_format* (strptime), or ISO 8601 when None.

    Raises:
        FieldError: If the text does not match.
    """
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
    """Convert a cleaned raw value to the type of canonical field *field_name*.

    Args:
        field_name: Canonical field name; decides date, number or text.
        mapping: The field mapping (optional, sign, date_format).
        raw: Cleaned raw text, or None when the source is absent.
        date_format: Fallback date format (the blueprint's ``[read] date_format``).
        decimal_separator: Decimal separator for numbers.
        thousands_separator: Thousands separator for numbers.

    Returns:
        A date, Decimal or str; None only when the mapping is optional and the value is empty.

    Raises:
        FieldError: If the value is absent or empty (and not optional), or malformed.
    """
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
    """Assigns per-file account keys ``acct-1``, ``acct-2`` ... in order of first appearance."""

    def __init__(self, alias: str | None = None) -> None:
        """Create the key registry.

        Args:
            alias: Fixed alias for a single-account export; all records get the same key.
        """
        self._alias = alias
        self._keys: dict[str, str] = {}

    def key_for(self, identifier: str) -> str:
        """Return the key for a raw identifier (or the fixed-alias key)."""
        ident = "" if self._alias is not None else identifier
        if ident not in self._keys:
            self._keys[ident] = f"acct-{len(self._keys) + 1}"
        return self._keys[ident]

    def identifiers(self) -> dict[str, str]:
        """Return key -> raw identifier (empty for fixed-alias exports)."""
        if self._alias is not None:
            return {}
        return {key: ident for ident, key in self._keys.items()}

    def aliases(self) -> dict[str, str]:
        """Return key -> fixed alias (empty unless the blueprint declares an alias)."""
        if self._alias is None:
            return {}
        return {key: self._alias for key in self._keys.values()}


def asset_class_or_none(text: Any) -> AssetClass | None:
    """Map an asset class string to the enum by value or name; None if empty or unknown."""
    if not isinstance(text, str) or not text.strip():
        return None
    token = text.strip().upper()
    for member in AssetClass:
        if token in (member.value, member.name):
            return member
    return None


def asset_class(text: Any) -> AssetClass:
    """Map an asset class string to the enum by value or name; unknown or empty gives OTHER."""
    return asset_class_or_none(text) or AssetClass.OTHER


def asset_class_warning(label: str, number: int, values: dict[str, Any]) -> str | None:
    """Return a warning when a mapped asset_class is empty or unknown (value not echoed)."""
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
    """Build a Transaction from converted canonical values.

    Raises:
        FieldError: If the currency is empty or an original amount lacks its currency.
    """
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
    """Build a BalanceSnapshot from converted canonical values."""
    return BalanceSnapshot(
        account_id=key,
        as_of=values["as_of"],
        balance=Money(values["balance"], _currency(values)),
        batch_id="",
    )


def make_position(values: dict[str, Any], key: str) -> PositionSnapshot:
    """Build a PositionSnapshot from converted canonical values."""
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


def build(
    record_type: RecordType, values: dict[str, Any], key: str
) -> Transaction | BalanceSnapshot | PositionSnapshot:
    """Build the canonical record of *record_type* from converted values.

    Args:
        record_type: ``transactions``, ``balances`` or ``positions``.
        values: Canonical field name -> converted value.
        key: Per-file account key.

    Raises:
        FieldError: If a required canonical value is missing or inconsistent.
    """
    for name in REQUIRED_FIELDS[record_type]:
        if values.get(name) is None:
            raise FieldError(f"field {name}: required value is missing")
    if record_type == "transactions":
        return make_transaction(values, key)
    if record_type == "balances":
        return make_balance(values, key)
    return make_position(values, key)
