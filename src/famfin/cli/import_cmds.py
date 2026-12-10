"""CLI command bodies for importing, showing positions and approving blueprints."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from famfin.adapters.config_accounts import ConfigAccountResolver
from famfin.adapters.filestore import FilesystemStore
from famfin.app.approval import ApprovalService
from famfin.app.import_service import ImportOutcome, ImportService
from famfin.app.registry import ParserRegistry
from famfin.app.reports import ReportService
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.xml import XmlParser
from famfin.cli.blueprint_cmds import (
    DirOption,
    load_blueprints,
    resolve_blueprint,
    sample_for,
)
from famfin.cli.home_cmds import cli_errors, open_home
from famfin.ports import Parser

_PARSERS: list[Parser] = [DelimitedParser(), XmlParser()]


def _describe(outcome: ImportOutcome) -> str:
    if outcome.status == "imported" and outcome.batch is not None:
        counts = ", ".join(f"{k}={v}" for k, v in sorted(outcome.batch.counts.items()))
        line = f"imported {outcome.file_name}: {counts}"
        for warning in outcome.batch.warnings:
            line += f"\n  warning: {warning}"
        if outcome.reason:
            line += f"\n  warning: {outcome.reason}"
        return line
    if outcome.status == "already_imported":
        return f"already imported {outcome.file_name}: {outcome.reason}"
    return f"failed {outcome.file_name}: {outcome.reason} (file left in place)"


def run_import(file: Path | None, blueprint: str | None) -> None:
    """Import one file, or every file in the inbox, and print a per-file summary.

    Exits with code 1 when any file failed.

    Args:
        file: A file to import; the whole inbox when None.
        blueprint: Optional ``id@version`` to force.
    """
    with cli_errors():
        home = open_home()
        config = home.config()
        loader = load_blueprints(None)
        service = ImportService(
            FilesystemStore(home.root),
            loader,
            _PARSERS,
            home.repo(),
            ConfigAccountResolver(config),
        )
        if file is not None:
            if not file.is_file():
                raise FileNotFoundError("the file to import does not exist")
            outcomes = [service.import_file(file, blueprint)]
        else:
            outcomes = service.import_inbox(blueprint)
    if not outcomes:
        typer.echo("Nothing to import: the inbox is empty.")
    for outcome in outcomes:
        typer.echo(_describe(outcome))
    if any(o.status == "failed" for o in outcomes):
        raise typer.Exit(1)


def show_positions(date_text: str | None, account: str | None) -> None:
    """Print the stored positions as a table.

    Args:
        date_text: ``YYYY-MM-DD`` or None for the latest snapshot per account.
        account: Account alias filter.
    """
    with cli_errors():
        as_of: date | None = None
        if date_text is not None:
            try:
                as_of = date.fromisoformat(date_text)
            except ValueError:
                raise ValueError("--date must be YYYY-MM-DD") from None
        repo = open_home().repo()
        reports = ReportService(repo)
        positions = reports.positions(as_of, account)
        aliases = reports.account_aliases()
        if not positions:
            typer.echo("No positions found.")
            return
        table = Table("Account", "As of", "Symbol", "Quantity", "Price", "Market value", "Currency")
        for p in positions:
            table.add_row(
                aliases.get(p.account_id, p.account_id),
                p.as_of.isoformat(),
                p.instrument.symbol,
                format(p.quantity, "f"),
                format(p.price.amount, "f"),
                format(p.market_value.amount, "f"),
                p.market_value.currency,
            )
        Console(width=120).print(table)


def approve_blueprint(
    blueprint_id: str,
    fixtures: Path | None,
    dir_: DirOption,
) -> None:
    """Approve a blueprint: write ``expected.json`` from its sample and flip its status.

    Refuses when the blueprint is already approved or ``expected.json`` exists. The status is
    changed by a textual edit of the ``status = "draft"`` line.

    Args:
        blueprint_id: Blueprint id (newest version) or ``id@version``.
        fixtures: Fixtures root override.
        dir_: Extra blueprint directories.
    """
    with cli_errors():
        loader = load_blueprints(dir_)
        bp = resolve_blueprint(loader, blueprint_id)
        sample = sample_for(loader, bp, fixtures)
        service = ApprovalService(ParserRegistry(_PARSERS))
        expected = service.approve(bp, loader.path_of(bp.id, bp.version), sample)
    typer.echo(f"Approved {bp.id}@{bp.version}: wrote {expected} and set status = approved.")
    typer.echo("Commit the blueprint and fixtures in the private repository.")
