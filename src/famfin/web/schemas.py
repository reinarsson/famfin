from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from famfin.app.report_models import NetWorthPoint
from famfin.web.ranges import SeriesRange

CHANGE_PERCENT_PLACES = Decimal("0.0001")
PERCENT_FACTOR = Decimal(100)


class SeriesPoint(BaseModel):
    date: date
    total: Decimal
    complete: bool


class SeriesChange(BaseModel):
    amount: Decimal
    # None when the first point is zero.
    percent: Decimal | None
    # False when any point in the range lacks a rate, so the change may be misleading.
    complete: bool


class NetWorthSeriesResponse(BaseModel):
    range: SeriesRange
    currency: str
    points: list[SeriesPoint]
    change: SeriesChange | None


def series_response(
    selected: SeriesRange, currency: str, points: list[NetWorthPoint]
) -> NetWorthSeriesResponse:
    body = [SeriesPoint(date=p.as_of, total=p.total.amount, complete=p.complete) for p in points]
    return NetWorthSeriesResponse(
        range=selected, currency=currency, points=body, change=_change(body)
    )


def _change(points: list[SeriesPoint]) -> SeriesChange | None:
    if len(points) < 2:
        return None
    first, last = points[0], points[-1]
    amount = last.total - first.total
    percent = None
    if first.total != 0:
        percent = (amount / first.total * PERCENT_FACTOR).quantize(CHANGE_PERCENT_PLACES)
    return SeriesChange(amount=amount, percent=percent, complete=all(p.complete for p in points))
