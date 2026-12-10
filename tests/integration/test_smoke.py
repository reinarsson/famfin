"""Smoke tests: all packages import cleanly and the CLI help works."""

import importlib

import pytest
from typer.testing import CliRunner

from famfin.cli.main import app

PACKAGES = [
    "famfin",
    "famfin.domain",
    "famfin.domain.money",
    "famfin.domain.model",
    "famfin.ports",
    "famfin.blueprints",
    "famfin.blueprints.model",
    "famfin.blueprints.loader",
    "famfin.blueprints.delimited",
    "famfin.blueprints.xml",
    "famfin.parsers",
    "famfin.app",
    "famfin.app.import_service",
    "famfin.app.registry",
    "famfin.app.processors",
    "famfin.app.reports",
    "famfin.adapters",
    "famfin.adapters.filestore",
    "famfin.adapters.sqlite_repo",
    "famfin.config",
    "famfin.config.paths",
    "famfin.config.loader",
    "famfin.cli",
    "famfin.cli.main",
]


@pytest.mark.parametrize("package", PACKAGES)
def test_package_importable(package: str) -> None:
    """All famfin packages must import without error."""
    importlib.import_module(package)


def test_famfin_help() -> None:
    """famfin --help must exit 0 and mention the app name."""
    runner = CliRunner()
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "famfin" in result.output.lower()


def test_famfin_subcommand_help() -> None:
    """Every sub-app must respond to --help."""
    runner = CliRunner()
    for sub in ("batches", "show", "blueprints"):
        result = runner.invoke(app, [sub, "--help"])
        assert result.exit_code == 0, f"{sub} --help failed: {result.output}"
