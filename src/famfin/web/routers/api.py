from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from starlette.concurrency import run_in_threadpool

from famfin.app.report_models import NetWorthPoint
from famfin.web.deps import BaseCurrencyDep, ClockDep, MemberDep, ReportsDep, ReportsPort
from famfin.web.ranges import DEFAULT_RANGE, SeriesRange, range_start
from famfin.web.schemas import NetWorthSeriesResponse, SeriesPoint, series_response, to_point

router = APIRouter(prefix="/api/v1", tags=["net-worth"])


# The change over a range is measured from the range start, so a sparse series (for example
# monthly exports) still has a baseline: the value known on that day from earlier snapshots.
def _build_points(
    reports: ReportsPort, start: date | None, today: date, member: str | None
) -> list[SeriesPoint]:
    points = [to_point(p) for p in reports.net_worth_series(start, today, member)]
    if start is None or any(p.date == start for p in points):
        return points
    anchor = reports.net_worth(start, member)
    if anchor.data_as_of is None:
        return points
    anchor_point = NetWorthPoint(as_of=start, total=anchor.total, complete=anchor.complete)
    return [to_point(anchor_point, range_start=True), *points]


@router.get("/net-worth/series")
async def net_worth_series(
    reports: ReportsDep,
    clock: ClockDep,
    currency: BaseCurrencyDep,
    member: MemberDep,
    selected: Annotated[SeriesRange, Query(alias="range")] = DEFAULT_RANGE,
) -> NetWorthSeriesResponse:
    today = clock.today()
    points = await run_in_threadpool(
        _build_points, reports, range_start(selected, today), today, member
    )
    return series_response(selected, currency, points)
