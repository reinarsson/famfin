from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader

from famfin.app.report_models import ACCOUNT_VALUE_LABEL, AllocationBucket
from famfin.domain.model import JOINT_OWNER
from famfin.ports import Clock
from famfin.web import formatting
from famfin.web.deps import ReportsPort
from famfin.web.errors import register_error_handlers
from famfin.web.routers import api, cash, investments, networth
from famfin.web.security import LocalOnlyMiddleware

DEFAULT_PORT = 8000
WEB_DIR = Path(__file__).parent


def build_templates() -> Jinja2Templates:
    environment = Environment(loader=FileSystemLoader(WEB_DIR / "templates"), autoescape=True)
    templates = Jinja2Templates(env=environment)
    environment.globals["JOINT_OWNER"] = JOINT_OWNER
    environment.globals["ACCOUNT_VALUE_LABEL"] = ACCOUNT_VALUE_LABEL
    environment.globals["ACCOUNT_VALUATION_BUCKET"] = AllocationBucket.ACCOUNT_VALUATION.value
    filters = environment.filters
    filters["money"] = formatting.money_filter
    filters["quantity"] = formatting.quantity_filter
    filters["price"] = formatting.price_filter
    filters["percent"] = formatting.percent_filter
    filters["age"] = formatting.age_filter
    filters["label"] = formatting.label_filter
    filters["gain_class"] = formatting.gain_class_filter
    filters["no_rate"] = formatting.no_rate_filter
    return templates


def create_app(
    reports: ReportsPort,
    clock: Clock,
    base_currency: str,
    *,
    members: tuple[str, ...] = (),
    port: int = DEFAULT_PORT,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        if on_shutdown is not None:
            on_shutdown()

    app = FastAPI(
        title="famfin", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.reports = reports
    app.state.clock = clock
    app.state.base_currency = base_currency
    app.state.members = members
    app.state.templates = build_templates()
    app.add_middleware(LocalOnlyMiddleware, port=port)
    register_error_handlers(app)
    app.include_router(networth.router)
    app.include_router(investments.router)
    app.include_router(cash.router)
    app.include_router(api.router)
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    return app
