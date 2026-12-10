"""famfin CLI: entry point for all v0.1 commands."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from famfin.cli import home_cmds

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
    raise NotImplementedError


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
    raise NotImplementedError


@blueprints_app.command(name="list")
def blueprints_list() -> None:
    """List all available blueprints."""
    raise NotImplementedError


@blueprints_app.command()
def validate() -> None:
    """Validate all blueprints against the schema."""
    raise NotImplementedError


@blueprints_app.command()
def test(
    blueprint_id: Annotated[str, typer.Argument(help="Blueprint id to test.")],
    file: Annotated[
        Path | None,
        typer.Option("--file", "-f", help="File to parse (uses fixture sample if omitted)."),
    ] = None,
) -> None:
    """Parse a sample file with a blueprint and print the canonical rows."""
    raise NotImplementedError


@blueprints_app.command()
def approve(
    blueprint_id: Annotated[str, typer.Argument(help="Blueprint id to approve.")],
) -> None:
    """Approve a blueprint: write expected.json from the fixture sample."""
    raise NotImplementedError


@blueprints_app.command()
def schema() -> None:
    """Write the Blueprint JSON Schema for editor validation."""
    raise NotImplementedError
