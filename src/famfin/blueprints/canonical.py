"""Canonical serialization of a ParseResult: the content of ``expected.json``.

The output is deterministic and safe to store: account identifiers are masked, Decimals are
strings (``format(d, "f")``, trailing zeros kept as parsed), dates are ISO 8601, rows are sorted.

Shape::

    {
      "accounts":     [{"key": "acct-1", "identifier": "****567"}  # or {"key", "alias"}
                       ...],                                       # sorted by key
      "transactions": [{"account", "booking_date", "value_date", "amount", "currency",
                        "original_amount", "original_currency", "description",
                        "counterparty", "reference"}, ...],
      "balances":     [{"account", "as_of", "balance", "currency"}, ...],
      "positions":    [{"account", "as_of", "symbol", "isin", "asset_class", "currency",
                        "quantity", "price", "market_value", "cost_basis"}, ...],
      "warnings":     ["..."]
    }

``account`` is the per-file key (``acct-1`` ...). Rows are sorted by their values in the field
order above (text comparison). Missing optional values are ``null``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from famfin.domain.money import Money
from famfin.ports import ParseResult


def mask(identifier: str) -> str:
    """Mask an account identifier: ``****`` plus its last 3 characters (none if 3 or fewer)."""
    return "****" + (identifier[-3:] if len(identifier) > 3 else "")


def _dec(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _money(value: Money | None) -> tuple[str | None, str | None]:
    return (None, None) if value is None else (_dec(value.amount), value.currency)


def _iso(value: Any) -> str:
    return str(value.isoformat())


def _sorted(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: [str(v) for v in row.values()])


def to_canonical(result: ParseResult) -> dict[str, Any]:
    """Convert a ParseResult to its canonical, JSON-serializable form.

    Args:
        result: Parser output with per-file account keys.

    Returns:
        A dict with ``accounts``, ``transactions``, ``balances``, ``positions`` and ``warnings``
        (shape in the module docstring). Raw account identifiers never appear.
    """
    accounts: list[dict[str, Any]] = [
        {"key": key, "identifier": mask(ident)} for key, ident in result.account_identifiers.items()
    ] + [{"key": key, "alias": alias} for key, alias in result.account_aliases.items()]
    transactions = []
    for t in result.transactions:
        orig_amount, orig_cur = _money(t.original_amount)
        transactions.append(
            {
                "account": t.account_id,
                "booking_date": _iso(t.booking_date),
                "value_date": _iso(t.value_date),
                "amount": _dec(t.amount.amount),
                "currency": t.amount.currency,
                "original_amount": orig_amount,
                "original_currency": orig_cur,
                "description": t.description,
                "counterparty": t.counterparty,
                "reference": t.reference,
            }
        )
    balances = [
        {
            "account": b.account_id,
            "as_of": _iso(b.as_of),
            "balance": _dec(b.balance.amount),
            "currency": b.balance.currency,
        }
        for b in result.balances
    ]
    positions = [
        {
            "account": p.account_id,
            "as_of": _iso(p.as_of),
            "symbol": p.instrument.symbol,
            "isin": p.instrument.isin,
            "asset_class": p.instrument.asset_class.value,
            "currency": p.instrument.currency,
            "quantity": _dec(p.quantity),
            "price": _dec(p.price.amount),
            "market_value": _dec(p.market_value.amount),
            "cost_basis": _dec(p.cost_basis.amount) if p.cost_basis else None,
        }
        for p in result.positions
    ]
    return {
        "accounts": sorted(accounts, key=lambda a: a["key"]),
        "transactions": _sorted(transactions),
        "balances": _sorted(balances),
        "positions": _sorted(positions),
        "warnings": list(result.warnings),
    }


def to_json(result: ParseResult) -> str:
    """Return the canonical form as stable, indented JSON ending with a newline."""
    return json.dumps(to_canonical(result), indent=2, ensure_ascii=False) + "\n"
