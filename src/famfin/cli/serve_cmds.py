from __future__ import annotations

import typer
import uvicorn

from famfin.adapters.clock import SystemClock
from famfin.adapters.ledger_fx import LedgerFxRates
from famfin.app.reports import ReportService
from famfin.cli.home_cmds import cli_errors, open_home
from famfin.web.app import create_app

# Fixed on purpose: the dashboard is never reachable from other machines (docs/SPEC.md S7).
SERVE_HOST = "127.0.0.1"


def run_serve(port: int) -> None:
    with cli_errors():
        home = open_home()
        config = home.config()
        repo = home.repo()
        reports = ReportService(
            repo,
            LedgerFxRates(repo),
            config.base_currency,
            SystemClock(),
            config.accounts,
            {source.id: source.name for source in config.sources},
        )
        app = create_app(
            reports,
            SystemClock(),
            config.base_currency,
            members=config.members,
            port=port,
            on_shutdown=repo.close,
        )
    typer.echo(f"famfin dashboard at http://{SERVE_HOST}:{port}/ (Ctrl+C to stop)")
    uvicorn.run(app, host=SERVE_HOST, port=port)
