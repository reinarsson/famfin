from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Any

from famfin.blueprints.model import Blueprint
from famfin.ports import ParseResult

# Failures name only counts, record types, field names and account keys, never file values;
# see docs/SPEC.md "Import flow" (Failure).
_GETTERS: dict[str, dict[str, Callable[[Any], Any]]] = {
    "transactions": {
        "booking_date": lambda r: r.booking_date,
        "value_date": lambda r: r.value_date,
        "amount": lambda r: r.amount.amount,
        "currency": lambda r: r.amount.currency,
        "original_amount": lambda r: r.original_amount and r.original_amount.amount,
        "original_currency": lambda r: r.original_amount and r.original_amount.currency,
        "description": lambda r: r.description,
        "counterparty": lambda r: r.counterparty,
        "reference": lambda r: r.reference,
    },
    "balances": {
        "as_of": lambda r: r.as_of,
        "balance": lambda r: r.balance.amount,
        "currency": lambda r: r.balance.currency,
    },
    "positions": {
        "as_of": lambda r: r.as_of,
        "symbol": lambda r: r.instrument.symbol,
        "isin": lambda r: r.instrument.isin,
        "asset_class": lambda r: r.instrument.asset_class,
        "currency": lambda r: r.instrument.currency,
        "quantity": lambda r: r.quantity,
        "price": lambda r: r.price.amount,
        "market_value": lambda r: r.market_value.amount,
        "cost_basis": lambda r: r.cost_basis and r.cost_basis.amount,
    },
    "valuations": {
        "as_of": lambda r: r.as_of,
        "total_value": lambda r: r.total_value.amount,
        "currency": lambda r: r.total_value.currency,
        "cost": lambda r: r.cost and r.cost.amount,
    },
    "rates": {
        "as_of": lambda r: r.as_of,
        "from_currency": lambda r: r.from_currency,
        "to_currency": lambda r: r.to_currency,
        "rate": lambda r: r.rate,
    },
}


def _missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _continuity_breaks(result: ParseResult) -> dict[str, int]:
    balances: dict[str, list[Any]] = defaultdict(list)
    last: dict[tuple[str, date], Any] = {}
    for bal in result.balances:
        last[(bal.account_id, bal.as_of)] = bal  # the last balance per (account, day) wins
    for (account, _), bal in last.items():
        balances[account].append(bal)
    transactions: dict[str, list[Any]] = defaultdict(list)
    for txn in result.transactions:
        transactions[txn.account_id].append(txn)
    breaks: dict[str, int] = {}
    for key, series in balances.items():
        series.sort(key=lambda b: b.as_of)
        bad = 0
        for before, after in pairwise(series):
            lo: date = before.as_of
            hi: date = after.as_of
            moved = sum(
                (t.amount.amount for t in transactions[key] if lo < t.booking_date <= hi),
                Decimal(0),
            )
            if before.balance.amount + moved != after.balance.amount:
                bad += 1
        if bad:
            breaks[key] = bad
    return breaks


def validate_result(blueprint: Blueprint, result: ParseResult) -> None:
    rules = blueprint.validation
    records: dict[str, list[Any]] = {
        "transactions": result.transactions,
        "balances": result.balances,
        "positions": result.positions,
        "rates": result.rates,
        "valuations": result.valuations,
    }
    failures: list[str] = []
    # Rates are auxiliary reference data: they must not satisfy min_rows for the main records,
    # unless the blueprint produces nothing else; see docs/blueprints.md "[validate]".
    counted = [
        v
        for k, v in records.items()
        if k != "rates" or set(blueprint.blueprint.produces) == {"rates"}
    ]
    total = sum(len(v) for v in counted)
    if total < rules.min_rows:
        failures.append(f"expected at least {rules.min_rows} record(s), found {total}")
    for field_name in rules.required_fields:
        for record_type, rows in records.items():
            getter = _GETTERS[record_type].get(field_name)
            if getter is None:
                continue
            empty = sum(1 for r in rows if _missing(getter(r)))
            if empty:
                failures.append(
                    f"[{record_type}] required field {field_name} is empty in {empty} record(s)"
                )
    if rules.currencies:
        allowed = {c.upper() for c in rules.currencies}
        for record_type, rows in records.items():
            getter = _GETTERS[record_type].get("currency")
            if getter is None:
                continue
            outside = sum(1 for r in rows if str(getter(r)).upper() not in allowed)
            if outside:
                failures.append(
                    f"[{record_type}] {outside} record(s) use a currency outside the allowed list"
                )
    if rules.balance_continuity and blueprint.transactions and blueprint.balances:
        for key, count in sorted(_continuity_breaks(result).items()):
            failures.append(f"balance continuity broken for account {key} in {count} interval(s)")
    if failures:
        raise ValueError(
            f"{blueprint.id}@{blueprint.version}: validation failed: " + "; ".join(failures)
        )
