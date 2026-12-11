from __future__ import annotations

import subprocess
from pathlib import Path

import bp_samples
import pytest
from bp_samples import write
from import_helpers import repo, run

from famfin.config.loader import FamfinConfig


def set_inbox(home: Path, value: str) -> None:
    path = home / "config" / "famfin.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(f"inbox = '{value}'\n{text}", encoding="utf-8")


def test_inbox_default_is_home_inbox(home: Path) -> None:
    assert FamfinConfig(home).inbox == (home / "inbox").resolve()


def test_inbox_absolute_path_is_used_as_given(home: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    set_inbox(home, target.as_posix())
    assert FamfinConfig(home).inbox == target.resolve()


def test_inbox_relative_path_resolves_from_config_dir(home: Path) -> None:
    set_inbox(home, "../drop")
    assert FamfinConfig(home).inbox == (home / "drop").resolve()


def test_inbox_tilde_expands_to_user_home(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_home = tmp_path / "user"
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("USERPROFILE", str(user_home))
    set_inbox(home, "~/downloads")
    assert FamfinConfig(home).inbox == (user_home / "downloads").resolve()


def test_import_missing_inbox_fails_and_creates_nothing(home: Path) -> None:
    set_inbox(home, "../nowhere")
    code, out = run("import")
    assert code == 1
    assert "../nowhere" in out
    assert "does not exist" in out
    assert not (home / "nowhere").exists()
    assert repo(home).list_batches() == []


def test_import_inbox_inside_git_working_tree_is_refused(home: Path, tmp_path: Path) -> None:
    work_tree = tmp_path / "work"
    work_tree.mkdir()
    subprocess.run(["git", "init", "-q", str(work_tree)], check=True)
    (work_tree / "in").mkdir()
    set_inbox(home, (work_tree / "in").as_posix())
    code, out = run("import")
    assert code == 1
    assert "git working tree" in out


def test_import_inbox_inside_archive_is_refused(home: Path) -> None:
    (home / "archive" / "sub").mkdir()
    set_inbox(home, "../archive/sub")
    code, out = run("import")
    assert code == 1
    assert "archive" in out


def test_import_inbox_equal_to_home_is_refused(home: Path) -> None:
    set_inbox(home, "..")
    code, out = run("import")
    assert code == 1
    assert "famfin home" in out


def test_import_custom_inbox_moves_file_to_home_archive(home: Path, tmp_path: Path) -> None:
    custom = tmp_path / "custom-inbox"
    custom.mkdir()
    set_inbox(home, custom.as_posix())
    write(custom, "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out
    assert not (custom / "report.xml").exists()
    assert len(list((home / "archive").rglob("report.xml"))) == 1


def test_import_missing_default_inbox_suggests_init(home: Path) -> None:
    (home / "inbox").rmdir()
    code, out = run("import")
    assert code == 1
    assert "famfin init" in out
