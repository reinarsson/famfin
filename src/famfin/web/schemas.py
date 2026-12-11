from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from famfin.app.report_models import NetWorthPoint
from famfin.web.formatting import (
    PERCENT_FACTOR,
    format_amount,
    format_signed_amount,
    format_signed_percent,
    quantize_half_even,
)
from famfin.web.ranges import SeriesRange

CHANGE_PERCENT_PLACES = Decimal("0.0001")
MIN_POINTS_FOR_CHANGE = 2


class SeriesPoint(BaseModel):
    date: date
    total: Decimal
    # Formatted on the server so the browser never does money arithmetic or rounding.
    total_display: str
    complete: bool
    # True for the synthetic point at the range start, valued from earlier snapshots.
    range_start: bool = False


class SeriesChange(BaseModel):
    amount: Decimal
    amount_display: str
    # None when the first total is zero or negative: a percentage would mislead.
    percent: Decimal | None
    percent_display: str | None
    # False when any point in the range lacks a rate, so the change may be misleading.
    complete: bool


class NetWorthSeriesResponse(BaseModel):
    range: SeriesRange
    currency: str
    points: list[SeriesPoint]
    change: SeriesChange | None


def to_point(point: NetWorthPoint, *, range_start: bool = False) -> SeriesPoint:
    return SeriesPoint(
        date=point.as_of,
        total=point.total.amount,
        total_display=format_amount(point.total.amount),
        complete=point.complete,
        range_start=range_start,
    )


def series_response(
    selected: SeriesRange, currency: str, points: list[SeriesPoint]
) -> NetWorthSeriesResponse:
    return NetWorthSeriesResponse(
        range=selected, currency=currency, points=points, change=_change(points)
    )


def _change(points: list[SeriesPoint]) -> SeriesChange | None:
    if len(points) < MIN_POINTS_FOR_CHANGE:
        return None
    first, last = points[0], points[-1]
    amount = last.total - first.total
    ratio = None if first.total <= 0 else amount / first.total
    return SeriesChange(
        amount=amount,
        amount_display=format_signed_amount(amount),
        percent=None
        if ratio is None
        else quantize_half_even(ratio * PERCENT_FACTOR, CHANGE_PERCENT_PLACES),
        percent_display=None if ratio is None else format_signed_percent(ratio),
        complete=all(p.complete for p in points),
    )
