from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from famfin.domain.money import Money
from famfin.ports import ParseResult


# Raw account identifiers never appear in output. See docs/SPEC.md S5.
def mask(identifier: str) -> str:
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
    canonical: dict[str, Any] = {
        "accounts": sorted(accounts, key=lambda a: a["key"]),
        "transactions": _sorted(transactions),
        "balances": _sorted(balances),
        "positions": _sorted(positions),
    }
    if result.rates:  # absent otherwise, so approved outputs of older blueprints stay identical
        canonical["rates"] = _sorted(
            [
                {
                    "as_of": _iso(r.as_of),
                    "from_currency": r.from_currency,
                    "to_currency": r.to_currency,
                    "rate": _dec(r.rate),
                }
                for r in result.rates
            ]
        )
    if result.valuations:  # absent otherwise, like rates
        canonical["valuations"] = _sorted(
            [
                {
                    "account": v.account_id,
                    "as_of": _iso(v.as_of),
                    "total_value": _dec(v.total_value.amount),
                    "currency": v.total_value.currency,
                    "cost": _dec(v.cost.amount) if v.cost else None,
                }
                for v in result.valuations
            ]
        )
    if result.period is not None:
        canonical["period"] = {"start": _iso(result.period[0]), "end": _iso(result.period[1])}
    canonical["warnings"] = list(result.warnings)
    return canonical


def to_json(result: ParseResult) -> str:
    return json.dumps(to_canonical(result), indent=2, ensure_ascii=False) + "\n"
