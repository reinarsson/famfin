from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from famfin.config.loader import ConfigError
from famfin.ports import InboxError

_INBOX_DIR = "inbox"


@dataclass(frozen=True)
class ResolvedInbox:
    path: Path
    shown: str


def resolve_inbox(home: Path, configured: object) -> Path:
    if configured is None:
        return (home / _INBOX_DIR).resolve()
    if not isinstance(configured, str) or not configured.strip():
        raise ConfigError("famfin.toml: inbox: must be a non-empty path string")
    try:
        path = Path(configured).expanduser()
        return path.resolve() if path.is_absolute() else (home / "config" / path).resolve()
    except (RuntimeError, ValueError, OSError):
        raise ConfigError(f"famfin.toml: inbox: cannot resolve path '{configured}'") from None


def _same_place(first: Path, second: Path) -> bool:
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


# docs/SPEC.md Configuration: only <home>/inbox may sit inside the home. Compared with normcase
# so letter case cannot bypass the rule on case-insensitive file systems.
def _refuse_inside_home(inbox: Path, home: Path, shown: str) -> None:
    if _same_place(inbox, home / _INBOX_DIR):
        return
    if any(_same_place(candidate, home) for candidate in (inbox, *inbox.parents)):
        raise InboxError(
            f"the inbox '{shown}' must not be inside the famfin home except <home>/inbox"
        )


# Same rule as the home itself (docs/SPEC.md S2).
def _refuse_inside_git_tree(inbox: Path, shown: str) -> None:
    for candidate in (inbox, *inbox.parents):
        if (candidate / ".git").exists():
            raise InboxError(f"the inbox '{shown}' must not be inside a git working tree")


def _require_folder(inbox: Path, shown: str, hint: str) -> None:
    if inbox.is_dir():
        return
    if inbox.exists():
        raise InboxError(f"the inbox '{shown}' is not a folder")
    raise InboxError(f"the inbox '{shown}' does not exist{hint}")


# Resolved only when importing from the inbox, so a bad value never blocks other commands.
def checked_inbox(home: Path, configured: object) -> ResolvedInbox:
    inbox = resolve_inbox(home, configured)
    shown = configured if isinstance(configured, str) else str(inbox)
    hint = "; run `famfin init`" if configured is None else ""
    try:
        _refuse_inside_home(inbox, home.resolve(), shown)
        _refuse_inside_git_tree(inbox, shown)
        _require_folder(inbox, shown, hint)
    except OSError as exc:
        raise InboxError(f"the inbox '{shown}' cannot be checked ({type(exc).__name__})") from None
    return ResolvedInbox(inbox, shown)
