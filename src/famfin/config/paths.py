from __future__ import annotations

import os
from pathlib import Path

import platformdirs


def resolve_home() -> Path:
    env = os.environ.get("FAMFIN_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return Path(platformdirs.user_data_dir("famfin", appauthor=False)).resolve()


# The home must not sit inside a git working tree. See docs/SPEC.md S2.
def guard_home(home: Path) -> None:
    resolved = home.resolve()
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            raise ValueError(
                "the famfin home must not be inside a git working tree; "
                "set FAMFIN_HOME to a directory outside any repository"
            )


def resolve_inbox(home: Path, configured: str | None) -> Path:
    if configured is None:
        return (home / "inbox").resolve()
    path = Path(configured).expanduser()
    return path.resolve() if path.is_absolute() else (home / "config" / path).resolve()


# See docs/SPEC.md S2: the configured inbox follows the same rules as the home.
def guard_inbox(inbox: Path, home: Path, configured: str | None) -> None:
    shown = configured if configured is not None else str(inbox)
    resolved_home = home.resolve()
    if inbox == resolved_home or inbox.is_relative_to(resolved_home / "archive"):
        raise ValueError(f"the inbox '{shown}' must not be the famfin home or inside its archive")
    for candidate in (inbox, *inbox.parents):
        if (candidate / ".git").exists():
            raise ValueError(f"the inbox '{shown}' must not be inside a git working tree")
    if not inbox.is_dir():
        hint = "; run `famfin init`" if configured is None else ""
        raise FileNotFoundError(f"the inbox '{shown}' does not exist{hint}")


def home_layout(home: Path) -> dict[str, Path]:
    return {name: home / name for name in ("config", "inbox", "archive", "data")}
