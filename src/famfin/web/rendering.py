from __future__ import annotations

from datetime import date

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from famfin.app.report_models import CashView, Holdings, NetWorth

# Templates are fed report objects directly; no separate view-model layer yet.
type Report = NetWorth | Holdings | CashView


def render_page(
    templates: Jinja2Templates,
    request: Request,
    template: str,
    active: str,
    currency: str,
    today: date,
    report: Report,
    **extra: object,
) -> HTMLResponse:
    context = {"active": active, "currency": currency, "today": today, "report": report, **extra}
    return templates.TemplateResponse(request, template, context)
