from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.config.loader import FamfinConfig
from famfin.config.paths import guard_home, home_layout, resolve_home
from famfin.ports import LedgerError


@dataclass(frozen=True)
class OpenHome:
    root: Path
    layout: dict[str, Path]

    def config(self) -> FamfinConfig:
        return FamfinConfig(self.root)

    def repo(self) -> SqliteLedgerRepository:
        return SqliteLedgerRepository(self.layout["data"] / "famfin.db")


@contextmanager
def cli_errors() -> Iterator[None]:
    try:
        yield
    except typer.Exit:
        raise
    except (ValueError, FileNotFoundError, RuntimeError, LedgerError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from None


def open_home() -> OpenHome:
    root = resolve_home()
    guard_home(root)
    return OpenHome(root=root, layout=home_layout(root))


def example_config_dir() -> Path:
    packaged = Path(str(resources.files("famfin.config") / "example"))
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parents[3] / "config.example"


def init_home() -> None:
    with cli_errors():
        home = open_home()
        example = example_config_dir()
        if not example.is_dir():
            raise FileNotFoundError("example config not found")
        for directory in home.layout.values():
            directory.mkdir(parents=True, exist_ok=True)
        copied = 0
        for source in sorted(p for p in example.iterdir() if p.is_file()):
            target = home.layout["config"] / source.name
            if not target.exists():
                shutil.copyfile(source, target)
                copied += 1
        typer.echo(f"famfin home ready at {home.root} ({copied} config file(s) created)")


def list_batches() -> None:
    with cli_errors():
        batches = open_home().repo().list_batches()
        if not batches:
            typer.echo("No batches imported yet.")
            return
        table = Table("Imported at", "File", "Blueprint", "Period", "Counts", "Warnings")
        for b in batches:
            counts = ", ".join(f"{k}={v}" for k, v in sorted(b.counts.items()))
            table.add_row(
                b.imported_at.strftime("%Y-%m-%d %H:%M:%S"),
                b.file_name,
                f"{b.blueprint_id}@{b.blueprint_version}",
                f"{b.period[0].isoformat()} to {b.period[1].isoformat()}" if b.period else "",
                counts,
                str(len(b.warnings)),
            )
        Console(width=120).print(table)
