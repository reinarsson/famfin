from __future__ import annotations

from datetime import date
from typing import Annotated, Protocol

from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.templating import Jinja2Templates

from famfin.app.report_models import CashView, Holdings, NetWorth, NetWorthPoint
from famfin.ports import Clock


class ReportsPort(Protocol):
    """What the web layer needs from the report service."""

    def net_worth(self, as_of: date | None = None, member: str | None = None) -> NetWorth: ...

    def net_worth_series(
        self, start: date | None = None, end: date | None = None, member: str | None = None
    ) -> list[NetWorthPoint]: ...

    def holdings(
        self, as_of: date | None = None, member: str | None = None, *, source: str | None = None
    ) -> Holdings: ...

    def cash(self, as_of: date | None = None, member: str | None = None) -> CashView: ...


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


UNKNOWN_MEMBER_DETAIL = "unknown household member"


# The input is never echoed back (docs/SPEC.md S5); absent means the household view.
def get_member(request: Request, member: Annotated[str | None, Query()] = None) -> str | None:
    if member is None:
        return None
    members: tuple[str, ...] = request.app.state.members
    if member not in members:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_MEMBER_DETAIL)
    return member


# The source id is validated by the report service, which knows the sources; see errors.py.
def get_source(source: Annotated[str | None, Query()] = None) -> str | None:
    return source


ReportsDep = Annotated[ReportsPort, Depends(get_reports)]
ClockDep = Annotated[Clock, Depends(get_clock)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
BaseCurrencyDep = Annotated[str, Depends(get_base_currency)]
MemberDep = Annotated[str | None, Depends(get_member)]
SourceDep = Annotated[str | None, Depends(get_source)]
