from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from famfin.web.deps import BaseCurrencyDep, ClockDep, MemberDep, ReportsDep, TemplatesDep
from famfin.web.rendering import render_page

router = APIRouter(include_in_schema=False)


@router.get("/investments", response_class=HTMLResponse)
async def investments_page(
    request: Request,
    reports: ReportsDep,
    clock: ClockDep,
    templates: TemplatesDep,
    currency: BaseCurrencyDep,
    member: MemberDep,
) -> HTMLResponse:
    report = await run_in_threadpool(reports.holdings, None, member)
    return render_page(
        templates,
        request,
        "investments.html",
        "investments",
        currency,
        clock.today(),
        report,
        member,
    )
