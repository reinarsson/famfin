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


def home_layout(home: Path) -> dict[str, Path]:
    return {name: home / name for name in ("config", "inbox", "archive", "data")}
