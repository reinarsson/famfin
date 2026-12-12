from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from famfin.app.report_models import HoldingRow
from famfin.web.formatting import format_amount, format_percent

# Slices drawn, the "Other" slice included; see docs/SPEC.md "Views".
MAX_PIE_SLICES = 12
OTHER_LABEL = "Other"


@dataclass(frozen=True)
class PieSlice:
    label: str
    # Numeric text for plotting position only; every shown figure is the server's string.
    value: str
    tooltip: str
    is_other: bool = False


@dataclass(frozen=True)
class PieData:
    currency: str
    slices: list[PieSlice]
    notes: list[str]


def _label(row: HoldingRow) -> str:
    return row.account_alias if row.is_valuation else row.symbol


def _note(count: int, reason: str) -> str:
    noun, verb = ("holding", "is") if count == 1 else ("holdings", "are")
    return f"{count} {noun} {reason} {verb} not shown"


def _notes(unrated: int, non_positive: int) -> list[str]:
    notes = []
    if unrated:
        notes.append(_note(unrated, "without a rate"))
    if non_positive:
        notes.append(_note(non_positive, "with a value of zero or less"))
    return notes


def _slice(label: str, value: Decimal, total: Decimal, currency: str, *, other: bool) -> PieSlice:
    text = f"{label}: {format_amount(value)} {currency} ({format_percent(value / total)})"
    return PieSlice(label=label, value=str(value), tooltip=text, is_other=other)


# One slice per holding by base value, largest first; the smallest merge into "Other" past the cap.
def build_pie(rows: list[HoldingRow], currency: str) -> PieData:
    entries: list[tuple[str, Decimal]] = []
    unrated = non_positive = 0
    for row in rows:
        if row.value.base is None:
            unrated += 1
        elif row.value.base.amount <= 0:
            non_positive += 1
        else:
            entries.append((_label(row), row.value.base.amount))
    entries.sort(key=lambda entry: entry[1], reverse=True)
    total = sum((amount for _, amount in entries), Decimal(0))
    slices = [_slice(label, amount, total, currency, other=False) for label, amount in entries]
    if len(entries) > MAX_PIE_SLICES:
        rest = sum((amount for _, amount in entries[MAX_PIE_SLICES - 1 :]), Decimal(0))
        slices = [
            *slices[: MAX_PIE_SLICES - 1],
            _slice(OTHER_LABEL, rest, total, currency, other=True),
        ]
    return PieData(currency=currency, slices=slices, notes=_notes(unrated, non_positive))
