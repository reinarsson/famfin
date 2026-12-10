"""CLI command bodies for importing, showing positions and approving blueprints."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from famfin.adapters.filestore import FilesystemStore
from famfin.app.account_resolver import ConfigAccountResolver
from famfin.app.import_service import ImportOutcome, ImportService
from famfin.app.reports import ReportService
from famfin.blueprints.canonical import to_json
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.xml import XmlParser
from famfin.cli.blueprint_cmds import DirOption, _loader, _resolve, sample_for
from famfin.cli.home_cmds import cli_errors, open_home

_STATUS_LINE = re.compile(r'^(status\s*=\s*)"draft"', re.MULTILINE)


def _describe(outcome: ImportOutcome) -> str:
    if outcome.status == "imported" and outcome.batch is not None:
        counts = ", ".join(f"{k}={v}" for k, v in sorted(outcome.batch.counts.items()))
        line = f"imported {outcome.file_name}: {counts}"
        for warning in outcome.batch.warnings:
            line += f"\n  warning: {warning}"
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
        loader = _loader(None)
        service = ImportService(
            FilesystemStore(home.root),
            loader,
            [DelimitedParser(), XmlParser()],
            home.repo(),
            ConfigAccountResolver(config),
        )
        if file is not None:
            if not file.is_file():
                raise FileNotFoundError("the file to import does not exist")
            outcomes = [service.import_file(file, blueprint)]
        else:
            outcomes = service.import_inbox()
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
    loader = _loader(dir_)
    bp = _resolve(loader, blueprint_id)
    ref = f"{bp.id}@{bp.version}"
    if bp.status == "approved":
        typer.echo(f"{ref} is already approved.", err=True)
        raise typer.Exit(1)
    sample = sample_for(loader, bp, fixtures)
    expected = sample.parent / "expected.json"
    if expected.exists():
        typer.echo(f"{expected.name} already exists next to the sample; refusing.", err=True)
        raise typer.Exit(1)
    toml_path = loader.path_of(bp.id, bp.version)
    text = toml_path.read_bytes().decode("utf-8")
    new_text, changed = _STATUS_LINE.subn(r'\1"approved"', text, count=1)
    if not changed:
        typer.echo(f'{toml_path.name}: no `status = "draft"` line to change.', err=True)
        raise typer.Exit(1)
    parser = DelimitedParser() if bp.kind == "delimited" else XmlParser()
    try:
        result = parser.parse(sample, bp)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    expected.write_text(to_json(result), encoding="utf-8", newline="\n")
    toml_path.write_bytes(new_text.encode("utf-8"))
    typer.echo(f"Approved {ref}: wrote {expected} and set status = approved.")
    typer.echo("Commit the blueprint and fixtures in the private repository.")
