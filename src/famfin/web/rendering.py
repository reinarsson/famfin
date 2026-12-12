from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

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
    member: str | None = None,
    source: str | None = None,
    **extra: object,
) -> HTMLResponse:
    members: tuple[str, ...] = request.app.state.members
    context = {
        "active": active,
        "currency": currency,
        "today": today,
        "report": report,
        "member": member,
        "members": members,
        # The selection travels as a query string on every link; absent means the household.
        "member_query": "" if member is None else "?" + urlencode({"member": member}),
        # Only the investments page takes a source; the member links keep it there.
        "source": source,
        "page_path": request.url.path,
        **extra,
    }
    return templates.TemplateResponse(request, template, context)
