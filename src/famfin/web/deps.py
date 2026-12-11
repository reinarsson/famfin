from __future__ import annotations

from datetime import date
from typing import Annotated, Protocol

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates

from famfin.app.report_models import CashView, Holdings, NetWorth, NetWorthPoint
from famfin.ports import Clock


class ReportsPort(Protocol):
    """What the web layer needs from the report service."""

    def net_worth(self, as_of: date | None = None) -> NetWorth: ...

    def net_worth_series(
        self, start: date | None = None, end: date | None = None
    ) -> list[NetWorthPoint]: ...

    def holdings(self, as_of: date | None = None) -> Holdings: ...

    def cash(self, as_of: date | None = None) -> CashView: ...


def get_reports(request: Request) -> ReportsPort:
    reports: ReportsPort = request.app.state.reports
    return reports


def get_clock(request: Request) -> Clock:
    clock: Clock = request.app.state.clock
    return clock


def get_templates(request: Request) -> Jinja2Templates:
    templates: Jinja2Templates = request.app.state.templates
    return templates


def get_base_currency(request: Request) -> str:
    currency: str = request.app.state.base_currency
    return currency


ReportsDep = Annotated[ReportsPort, Depends(get_reports)]
ClockDep = Annotated[Clock, Depends(get_clock)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
BaseCurrencyDep = Annotated[str, Depends(get_base_currency)]
