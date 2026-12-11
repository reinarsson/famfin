from __future__ import annotations

from pathlib import Path

import bp_samples
import pytest
from bp_samples import write
from import_helpers import run

from famfin.adapters.filestore import FilesystemStore
from famfin.config.inbox import checked_inbox, resolve_inbox
from famfin.config.loader import ConfigError, FamfinConfig
from famfin.ports import InboxError

NOT_HOME_INBOX = "must not be inside the famfin home except <home>/inbox"


def set_inbox(home: Path, value: str) -> None:
    set_inbox_literal(home, f"'{value}'")


def set_inbox_literal(home: Path, toml_value: str) -> None:
    path = home / "config" / "famfin.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(f"inbox = {toml_value}\n{text}", encoding="utf-8")


def ledger_file(home: Path) -> Path:
    return home / "data" / "famfin.db"


def test_resolve_inbox_default_is_home_inbox(home: Path) -> None:
    assert resolve_inbox(home, None) == (home / "inbox").resolve()


def test_resolve_inbox_absolute_path_is_used_as_given(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    assert resolve_inbox(tmp_path / "home", target.as_posix()) == target.resolve()


def test_resolve_inbox_relative_path_resolves_from_config_dir(home: Path) -> None:
    assert resolve_inbox(home, "../drop") == (home / "drop").resolve()


def test_resolve_inbox_tilde_expands_to_user_home(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_home = tmp_path / "user"
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("USERPROFILE", str(user_home))
    assert resolve_inbox(home, "~/downloads") == (user_home / "downloads").resolve()


def test_resolve_inbox_unresolvable_user_raises_config_error(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(self: Path) -> Path:
        raise RuntimeError("no such user")

    monkeypatch.setattr(Path, "expanduser", failing)
    with pytest.raises(
        ConfigError, match=r"famfin.toml: inbox: cannot resolve path '~nosuchuser/x'"
    ):
        resolve_inbox(home, "~nosuchuser/x")


def test_resolve_inbox_value_error_raises_config_error(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(self: Path) -> Path:
        raise ValueError("embedded null byte")

    monkeypatch.setattr(Path, "expanduser", failing)
    with pytest.raises(ConfigError, match="cannot resolve path 'bad'"):
        resolve_inbox(home, "bad")


def test_famfin_config_bad_inbox_value_still_loads(home: Path) -> None:
    set_inbox(home, "~nosuchuser/x")
    assert FamfinConfig(home).configured_inbox == "~nosuchuser/x"


def test_checked_inbox_permission_error_becomes_one_line_error(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(inbox: Path, shown: str, hint: str) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr("famfin.config.inbox._require_folder", denied)
    with pytest.raises(InboxError, match=r"the inbox '\.\./\.\./drop' cannot be checked"):
        checked_inbox(home, "../../drop")


def test_import_missing_inbox_fails_and_creates_nothing(home: Path) -> None:
    set_inbox(home, "../../nowhere")
    code, out = run("import")
    assert code == 1
    assert "error: the inbox '../../nowhere' does not exist\n" in out
    assert not (home.parent / "nowhere").exists()
    assert not ledger_file(home).exists()


def test_import_missing_default_inbox_suggests_init(home: Path) -> None:
    (home / "inbox").rmdir()
    code, out = run("import")
    assert code == 1
    assert "does not exist; run `famfin init`" in out
    assert not ledger_file(home).exists()


def test_import_inbox_that_is_a_file_fails_as_not_a_folder(home: Path) -> None:
    write(home.parent, "plain.txt", "x")
    set_inbox(home, "../../plain.txt")
    code, out = run("import")
    assert code == 1
    assert "error: the inbox '../../plain.txt' is not a folder" in out


def test_import_inbox_inside_git_working_tree_is_refused(home: Path, tmp_path: Path) -> None:
    work_tree = tmp_path / "work"
    (work_tree / ".git").mkdir(parents=True)
    (work_tree / "in").mkdir()
    configured = (work_tree / "in").as_posix()
    set_inbox(home, configured)
    code, out = run("import")
    assert code == 1
    assert f"error: the inbox '{configured}' must not be inside a git working tree" in out
    assert not ledger_file(home).exists()


@pytest.mark.parametrize(
    "configured", ["../archive/sub", "../archive", "../data", "../config", ".."]
)
def test_import_inbox_inside_home_other_than_default_is_refused(
    home: Path, configured: str
) -> None:
    (home / "archive" / "sub").mkdir()
    set_inbox(home, configured)
    code, out = run("import")
    assert code == 1
    assert f"error: the inbox '{configured}' {NOT_HOME_INBOX}" in out


def test_import_explicit_inbox_equal_to_default_is_accepted(home: Path) -> None:
    set_inbox(home, "../inbox")
    write(home / "inbox", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out


def test_import_custom_inbox_moves_file_to_home_archive(home: Path, tmp_path: Path) -> None:
    custom = tmp_path / "custom-inbox"
    custom.mkdir()
    set_inbox(home, custom.as_posix())
    write(custom, "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out
    assert not (custom / "report.xml").exists()
    assert len(list((home / "archive").rglob("report.xml"))) == 1


def test_import_tilde_inbox_through_cli_reads_user_folder(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_home = tmp_path / "user"
    (user_home / "downloads").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("USERPROFILE", str(user_home))
    set_inbox(home, "~/downloads")
    write(user_home / "downloads", "report.xml", bp_samples.BROKER_XML)
    code, out = run("import")
    assert code == 0, out
    assert len(list((home / "archive").rglob("report.xml"))) == 1


def test_import_explicit_file_works_while_configured_inbox_is_broken(
    home: Path, tmp_path: Path
) -> None:
    set_inbox(home, "~nosuchuser/x")
    loose = write(tmp_path, "report.xml", bp_samples.BROKER_XML)
    code, out = run("import", str(loose))
    assert code == 0, out
    assert len(list((home / "archive").rglob("report.xml"))) == 1


def test_import_permission_error_while_checking_inbox_prints_one_line(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(inbox: Path, shown: str, hint: str) -> None:
        raise PermissionError("denied")

    set_inbox(home, "../../drop")
    monkeypatch.setattr("famfin.config.inbox._require_folder", denied)
    code, out = run("import")
    assert code == 1
    assert out == "error: the inbox '../../drop' cannot be checked (PermissionError)\n"


def test_import_permission_error_while_listing_inbox_prints_one_line(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom = tmp_path / "custom-inbox"
    custom.mkdir()
    set_inbox(home, custom.as_posix())

    def denied(self: Path) -> list[Path]:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "iterdir", denied)
    code, out = run("import")
    assert code == 1
    assert out == f"error: the inbox '{custom.as_posix()}' cannot be listed (PermissionError)\n"


def test_list_inbox_permission_error_raises_inbox_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "in").mkdir()

    def denied(self: Path) -> list[Path]:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "iterdir", denied)
    store = FilesystemStore(tmp_path / "in", tmp_path / "archive", "label")
    with pytest.raises(InboxError, match="'label' cannot be listed"):
        store.list_inbox()


@pytest.mark.parametrize("toml_value", ['""', "5", "[1, 2]", '"  "'])
def test_import_wrong_shaped_inbox_fails_only_inbox_import(
    home: Path, tmp_path: Path, toml_value: str
) -> None:
    set_inbox_literal(home, toml_value)
    code, out = run("import")
    assert code == 1
    assert out == "error: famfin.toml: inbox: must be a non-empty path string\n"
    loose = write(tmp_path, "report.xml", bp_samples.BROKER_XML)
    assert run("import", str(loose))[0] == 0
    assert run("blueprints", "list")[0] == 0


def test_checked_inbox_home_path_in_other_letter_case_is_refused(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("famfin.config.inbox.os.path.normcase", str.lower)
    shouted = home.parent / "HOME" / "Data"
    with pytest.raises(InboxError, match="must not be inside the famfin home"):
        checked_inbox(home, shouted.as_posix())
