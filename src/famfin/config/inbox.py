from __future__ import annotations

from pathlib import Path

from famfin.config.loader import ConfigError

_INBOX_DIR = "inbox"


def resolve_inbox(home: Path, configured: str | None) -> Path:
    if configured is None:
        return (home / _INBOX_DIR).resolve()
    try:
        path = Path(configured).expanduser()
        return path.resolve() if path.is_absolute() else (home / "config" / path).resolve()
    except (RuntimeError, ValueError, OSError):
        raise ConfigError(f"famfin.toml: inbox: cannot resolve path '{configured}'") from None


# docs/SPEC.md Configuration: only <home>/inbox may sit inside the home.
def _refuse_inside_home(inbox: Path, home: Path, shown: str) -> None:
    if inbox != home / _INBOX_DIR and inbox.is_relative_to(home):
        raise ValueError(
            f"the inbox '{shown}' must not be inside the famfin home except <home>/inbox"
        )


# Same rule as the home itself (docs/SPEC.md S2).
def _refuse_inside_git_tree(inbox: Path, shown: str) -> None:
    for candidate in (inbox, *inbox.parents):
        if (candidate / ".git").exists():
            raise ValueError(f"the inbox '{shown}' must not be inside a git working tree")


def _require_folder(inbox: Path, shown: str, hint: str) -> None:
    if inbox.is_dir():
        return
    if inbox.exists():
        raise FileNotFoundError(f"the inbox '{shown}' is not a folder")
    raise FileNotFoundError(f"the inbox '{shown}' does not exist{hint}")


# Resolved only when importing from the inbox, so a bad value never blocks other commands.
def checked_inbox(home: Path, configured: str | None) -> Path:
    inbox = resolve_inbox(home, configured)
    shown = configured if configured is not None else str(inbox)
    hint = "; run `famfin init`" if configured is None else ""
    try:
        _refuse_inside_home(inbox, home.resolve(), shown)
        _refuse_inside_git_tree(inbox, shown)
        _require_folder(inbox, shown, hint)
    except OSError as exc:
        if isinstance(exc, FileNotFoundError):
            raise
        raise OSError(f"the inbox '{shown}' cannot be checked ({type(exc).__name__})") from None
    return inbox
