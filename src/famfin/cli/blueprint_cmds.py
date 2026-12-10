"""CLI commands for blueprints: list, validate, schema and test."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from famfin.blueprints.canonical import to_json
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader
from famfin.blueprints.model import Blueprint
from famfin.blueprints.xml import XmlParser
from famfin.cli.home_cmds import open_home

DirOption = Annotated[
    list[Path] | None,
    typer.Option("--dir", help="Extra blueprint directory (repeatable)."),
]


def configured_dirs(extra: list[Path] | None) -> tuple[list[Path], list[str]]:
    """Return blueprint directories (configured, then *extra*) and configuration problems.

    Uses the famfin home and ``FamfinConfig.blueprint_dirs``. A missing home or ``famfin.toml``
    is not a problem (a note is printed and only built-ins plus *extra* are used); an invalid
    config, a home inside a git tree, or a configured directory that does not exist is.

    Args:
        extra: Directories given with ``--dir``.
    """
    dirs: list[Path] = []
    problems: list[str] = []
    try:
        home = open_home()
        if (home.root / "config" / "famfin.toml").is_file():
            dirs.extend(home.config().blueprint_dirs)
        else:
            typer.echo(
                "note: no famfin.toml in the famfin home; using built-ins and --dir only.",
                err=True,
            )
    except (ValueError, OSError) as exc:
        problems.append(f"config: {exc}")
    for directory in dirs:
        if not directory.is_dir():
            problems.append(f"config: blueprint directory does not exist: {directory}")
    dirs.extend(extra or [])
    return dirs, problems


def load_blueprints(extra: list[Path] | None) -> BlueprintLoader:
    """Load blueprints from the configured and *extra* directories, reporting problems."""
    dirs, problems = configured_dirs(extra)
    for line in problems:
        typer.echo(f"warning: {line}", err=True)
    loader = BlueprintLoader(dirs, strict=False)
    for line in loader.errors:
        typer.echo(line, err=True)
    return loader


def resolve_blueprint(loader: BlueprintLoader, ref: str) -> Blueprint:
    """Resolve ``id`` (newest version) or ``id@n``."""
    try:
        if "@" in ref:
            bp_id, _, ver = ref.partition("@")
            return loader.load(bp_id, int(ver))
        return loader.newest(ref)
    except (KeyError, ValueError):
        typer.echo(f"No blueprint {ref} found.", err=True)
        raise typer.Exit(1) from None


def sample_for(loader: BlueprintLoader, bp: Blueprint, fixtures: Path | None) -> Path:
    """Return the fixture sample of *bp*: ``<fixtures>/<id>/<version>/sample.*``.

    The fixtures root defaults to ``<blueprint dir>/../fixtures``.

    Raises:
        typer.Exit: With code 1 when no sample, or more than one, exists.
    """
    root = fixtures or loader.path_of(bp.id, bp.version).parent.parent / "fixtures"
    folder = root / bp.id / str(bp.version)
    samples = sorted(folder.glob("sample.*")) if folder.is_dir() else []
    if not samples:
        typer.echo(f"No sample found: expected {folder / 'sample.*'}", err=True)
        raise typer.Exit(1)
    if len(samples) > 1:
        typer.echo(f"More than one sample in {folder}; keep exactly one sample.*", err=True)
        raise typer.Exit(1)
    return samples[0]


def blueprints_list(dir_: DirOption = None) -> None:
    """List all available blueprints."""
    loader = load_blueprints(dir_)
    for bp_id, version in loader.list_blueprints():
        bp = loader.load(bp_id, version)
        typer.echo(f"{bp_id}@{version}  {bp.kind}  {bp.status}  {bp.blueprint.source or '-'}")


def blueprints_validate(dir_: DirOption = None) -> None:
    """Validate all blueprints against the schema."""
    dirs, problems = configured_dirs(dir_)
    loader = BlueprintLoader(dirs, strict=False)
    errors = [*problems, *loader.errors]
    if errors:
        for line in errors:
            typer.echo(line, err=True)
        raise typer.Exit(1)
    typer.echo(f"{len(loader.list_blueprints())} blueprint(s) valid.")


def blueprints_schema(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write to this file, not stdout.")
    ] = None,
) -> None:
    """Write the Blueprint JSON Schema for editor validation."""
    text = json.dumps(Blueprint.model_json_schema(by_alias=True), indent=2) + "\n"
    if output is None:
        typer.echo(text, nl=False)
    else:
        output.write_text(text, encoding="utf-8")
        typer.echo(f"Schema written to {output}.")


def blueprints_test(
    blueprint_id: Annotated[str, typer.Argument(help="Blueprint id, or id@version.")],
    file: Annotated[
        Path | None,
        typer.Option("--file", "-f", help="File to parse (uses fixture sample if omitted)."),
    ] = None,
    fixtures: Annotated[
        Path | None,
        typer.Option("--fixtures", help="Fixtures root (default: <blueprint dir>/../fixtures)."),
    ] = None,
    dir_: DirOption = None,
) -> None:
    """Parse a sample file with a blueprint and print the canonical rows."""
    loader = load_blueprints(dir_)
    bp = resolve_blueprint(loader, blueprint_id)
    if file is None:
        file = sample_for(loader, bp, fixtures)
    if not file.is_file():
        typer.echo("The file to parse does not exist.", err=True)
        raise typer.Exit(1)
    parser = DelimitedParser() if bp.kind == "delimited" else XmlParser()
    try:
        result = parser.parse(file, bp)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    typer.echo(to_json(result), nl=False)


def register(app: typer.Typer) -> None:
    """Attach the blueprint commands to *app* (the ``blueprints`` sub-app)."""
    app.command(name="list")(blueprints_list)
    app.command(name="validate")(blueprints_validate)
    app.command(name="schema")(blueprints_schema)
    app.command(name="test")(blueprints_test)
