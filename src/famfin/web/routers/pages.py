from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from famfin.web.deps import BaseCurrencyDep, ClockDep, ReportsDep, TemplatesDep
from famfin.web.ranges import DEFAULT_RANGE, SeriesRange

router = APIRouter(include_in_schema=False)


def _render(
    templates: TemplatesDep,
    request: Request,
    name: str,
    active: str,
    currency: str,
    today: Any,
    report: Any,
    **extra: Any,
) -> HTMLResponse:
    context = {"active": active, "currency": currency, "today": today, "report": report, **extra}
    return templates.TemplateResponse(request, name, context)


@router.get("/", response_class=HTMLResponse)
async def net_worth_page(
    request: Request,
    reports: ReportsDep,
    clock: ClockDep,
    templates: TemplatesDep,
    currency: BaseCurrencyDep,
) -> HTMLResponse:
    report = await run_in_threadpool(reports.net_worth, None)
    return _render(
        templates,
        request,
        "networth.html",
        "net-worth",
        currency,
        clock.today(),
        report,
        ranges=list(SeriesRange),
        default_range=DEFAULT_RANGE,
    )


@router.get("/investments", response_class=HTMLResponse)
async def investments_page(
    request: Request,
    reports: ReportsDep,
    clock: ClockDep,
    templates: TemplatesDep,
    currency: BaseCurrencyDep,
) -> HTMLResponse:
    report = await run_in_threadpool(reports.holdings, None)
    return _render(
        templates, request, "investments.html", "investments", currency, clock.today(), report
    )


@router.get("/cash", response_class=HTMLResponse)
async def cash_page(
    request: Request,
    reports: ReportsDep,
    clock: ClockDep,
    templates: TemplatesDep,
    currency: BaseCurrencyDep,
) -> HTMLResponse:
    report = await run_in_threadpool(reports.cash, None)
    return _render(templates, request, "cash.html", "cash", currency, clock.today(), report)
