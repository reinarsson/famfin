from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from famfin.cli import serve_cmds
from famfin.cli.main import app

runner = CliRunner()


def test_serve_binds_to_loopback_with_the_given_port(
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


def test_serve_default_port_is_8000(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "home"))
    runner.invoke(app, ["init"])
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(serve_cmds.uvicorn, "run", lambda a, **kw: calls.append(kw))
    assert runner.invoke(app, ["serve"]).exit_code == 0
    assert calls == [{"host": "127.0.0.1", "port": 8000}]


def test_serve_has_no_host_option() -> None:
    result = runner.invoke(app, ["serve", "--host", "0.0.0.0"])
    assert result.exit_code != 0
    assert "--host" in result.output or "No such option" in result.output
    assert "--host" not in runner.invoke(app, ["serve", "--help"]).output


def test_serve_without_init_fails_with_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "empty-home"))
    result = runner.invoke(app, ["serve"])
    assert result.exit_code == 1
