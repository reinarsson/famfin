from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from famfin.web.deps import (
    BaseCurrencyDep,
    ClockDep,
    MemberDep,
    ReportsDep,
    SourceDep,
    TemplatesDep,
)
from famfin.web.pie import build_pie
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
    source: SourceDep,
) -> HTMLResponse:
    report = await run_in_threadpool(lambda: reports.holdings(None, member, source=source))
    pie = build_pie(report.rows, currency)
    return render_page(
        templates,
        request,
        "investments.html",
        "investments",
        currency,
        clock.today(),
        report,
        member,
        source=source,
        pie=pie,
        pie_data={"currency": pie.currency, "slices": [asdict(s) for s in pie.slices]},
    )
