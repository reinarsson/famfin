from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from famfin.cli import blueprint_cmds, home_cmds, import_cmds, serve_cmds
from famfin.web.app import DEFAULT_PORT

MIN_PORT = 1
MAX_PORT = 65535

app = typer.Typer(help="famfin — local-first household finance dashboard.")
batches_app = typer.Typer(help="Manage import batches.")
show_app = typer.Typer(help="Show data from the ledger.")
blueprints_app = typer.Typer(help="Manage and test blueprints.")

app.add_typer(batches_app, name="batches")
app.add_typer(show_app, name="show")
app.add_typer(blueprints_app, name="blueprints")


@app.command()
def init() -> None:
    """Initialise the famfin home directory."""
    home_cmds.init_home()


@app.command(name="import")
def import_cmd(
    file: Annotated[
        Path | None, typer.Argument(help="File to import (all inbox if omitted).")
    ] = None,
    blueprint: Annotated[
        str | None,
        typer.Option("--blueprint", "-b", help="Force a specific blueprint id@version."),
    ] = None,
) -> None:
    """Import export files from the inbox (or a specific file)."""
    import_cmds.run_import(file, blueprint)


@app.command()
def serve(
    port: Annotated[
        int, typer.Option("--port", min=MIN_PORT, max=MAX_PORT, help="Port to listen on.")
    ] = DEFAULT_PORT,
) -> None:
    """Serve the local dashboard on 127.0.0.1."""
    serve_cmds.run_serve(port)


@batches_app.command(name="list")
def batches_list() -> None:
    """List all import batches."""
    home_cmds.list_batches()


@show_app.command(name="positions")
def show_positions(
    date: Annotated[
        str | None,
        typer.Option("--date", help="Show positions as of YYYY-MM-DD."),
    ] = None,
    account: Annotated[
        str | None,
        typer.Option("--account", help="Filter by account alias."),
    ] = None,
) -> None:
    """Show portfolio positions."""
    import_cmds.show_positions(date, account)


@blueprints_app.command()
def approve(
    blueprint_id: Annotated[str, typer.Argument(help="Blueprint id to approve.")],
    fixtures: Annotated[
        Path | None,
        typer.Option("--fixtures", help="Fixtures root (default: <blueprint dir>/../fixtures)."),
    ] = None,
    dir_: blueprint_cmds.DirOption = None,
) -> None:
    """Approve a blueprint: write expected.json from the fixture sample."""
    import_cmds.approve_blueprint(blueprint_id, fixtures, dir_)


blueprint_cmds.register(blueprints_app)
