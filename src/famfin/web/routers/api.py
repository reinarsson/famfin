from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from starlette.concurrency import run_in_threadpool

from famfin.web.deps import BaseCurrencyDep, ClockDep, ReportsDep
from famfin.web.ranges import DEFAULT_RANGE, SeriesRange, range_start
from famfin.web.schemas import NetWorthSeriesResponse, series_response

router = APIRouter(prefix="/api/v1", tags=["net-worth"])


@router.get("/net-worth/series")
async def net_worth_series(
    reports: ReportsDep,
    clock: ClockDep,
    currency: BaseCurrencyDep,
    selected: Annotated[SeriesRange, Query(alias="range")] = DEFAULT_RANGE,
) -> NetWorthSeriesResponse:
    today = clock.today()
    points = await run_in_threadpool(reports.net_worth_series, range_start(selected, today), today)
    return series_response(selected, currency, points)
