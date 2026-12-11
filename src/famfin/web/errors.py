from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from famfin.ports import LedgerError

SERVICE_UNAVAILABLE = 503
INTERNAL_ERROR = 500


# Details are never echoed: they could carry identifiers (docs/SPEC.md S5).
async def ledger_error_handler(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": "the ledger could not be read"}, status_code=SERVICE_UNAVAILABLE)


async def unexpected_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": f"internal error ({type(exc).__name__})"}, status_code=INTERNAL_ERROR
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(LedgerError, ledger_error_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)
