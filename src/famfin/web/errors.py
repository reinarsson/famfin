from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from famfin.app.report_models import UnknownSourceError
from famfin.ports import LedgerError

SERVICE_UNAVAILABLE = 503
INTERNAL_ERROR = 500
UNPROCESSABLE = 422
NOT_FOUND = 404
UNKNOWN_SOURCE_DETAIL = "unknown source"

logger = logging.getLogger("famfin.web")


# Details are never echoed or logged: they could carry identifiers (docs/SPEC.md S5).
async def ledger_error_handler(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": "the ledger could not be read"}, status_code=SERVICE_UNAVAILABLE)


# The input is never echoed back (docs/SPEC.md S5).
async def unknown_source_handler(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": UNKNOWN_SOURCE_DETAIL}, status_code=NOT_FOUND)


# The input value is dropped on purpose; only the parameter location is reported.
async def validation_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [{"loc": list(e["loc"]), "msg": "invalid value"} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=UNPROCESSABLE)


def unexpected_error_response(exc: Exception) -> JSONResponse:
    logger.error("unexpected error handling a request (%s)", type(exc).__name__)
    return JSONResponse(
        {"detail": f"internal error ({type(exc).__name__})"}, status_code=INTERNAL_ERROR
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(LedgerError, ledger_error_handler)
    app.add_exception_handler(UnknownSourceError, unknown_source_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
