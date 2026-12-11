from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from famfin.cli import serve_cmds
from famfin.cli.main import app
from famfin.web.app import DEFAULT_PORT

runner = CliRunner()


def test_serve_given_port_binds_to_loopback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "home"))
    assert runner.invoke(app, ["init"]).exit_code == 0
    calls: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(serve_cmds.uvicorn, "run", lambda a, **kw: calls.append((a, kw)))
    result = runner.invoke(app, ["serve", "--port", "8765"])
    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:8765/" in result.output
    assert len(calls) == 1 and calls[0][1] == {"host": "127.0.0.1", "port": 8765}


def test_serve_no_port_uses_default_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "home"))
    runner.invoke(app, ["init"])
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(serve_cmds.uvicorn, "run", lambda a, **kw: calls.append(kw))
    assert runner.invoke(app, ["serve"]).exit_code == 0
    assert calls == [{"host": "127.0.0.1", "port": DEFAULT_PORT}]


def test_serve_host_option_is_rejected() -> None:
    result = runner.invoke(app, ["serve", "--host", "0.0.0.0"])
    assert result.exit_code != 0
    assert "--host" in result.output or "No such option" in result.output
    assert "--host" not in runner.invoke(app, ["serve", "--help"]).output


def test_serve_without_init_exits_1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "empty-home"))
    result = runner.invoke(app, ["serve"])
    assert result.exit_code == 1


@pytest.mark.parametrize("port", ["0", "65536", "-1"])
def test_serve_port_out_of_range_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, port: str
) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "home"))
    runner.invoke(app, ["init"])
    calls: list[Any] = []
    monkeypatch.setattr(serve_cmds.uvicorn, "run", lambda a, **kw: calls.append(kw))
    assert runner.invoke(app, ["serve", "--port", port]).exit_code != 0
    assert calls == []


def test_serve_newer_database_version_prints_one_line_error_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("FAMFIN_HOME", str(home))
    runner.invoke(app, ["init"])
    with closing(sqlite3.connect(home / "data" / "famfin.db")) as conn:
        conn.execute("PRAGMA user_version = 99")
    result = runner.invoke(app, ["serve"])
    assert result.exit_code == 1
    assert result.output.startswith("error:") and "Traceback" not in result.output
