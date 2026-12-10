"""famfin home directory resolution and safety guard."""

from __future__ import annotations

import os
from pathlib import Path

import platformdirs


def resolve_home() -> Path:
    """Return the famfin home directory.

    Uses the ``FAMFIN_HOME`` environment variable when set; otherwise falls
    back to ``platformdirs.user_data_dir("famfin", appauthor=False)``.

    Returns:
        The resolved home directory path (not guaranteed to exist).
    """
    env = os.environ.get("FAMFIN_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return Path(platformdirs.user_data_dir("famfin", appauthor=False)).resolve()


def guard_home(home: Path) -> None:
    """Raise an error if *home* is inside a git working tree.

    The home and every parent directory are checked for a ``.git`` entry.

    Args:
        home: Directory to check.

    Raises:
        ValueError: If *home* is inside a git working tree.
    """
    resolved = home.resolve()
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            raise ValueError(
                "the famfin home must not be inside a git working tree; "
                "set FAMFIN_HOME to a directory outside any repository"
            )


def home_layout(home: Path) -> dict[str, Path]:
    """Return the standard sub-directory layout for *home*.

    Args:
        home: Root famfin home directory.

    Returns:
        Mapping of name to path: config, inbox, archive, data.
    """
    return {name: home / name for name in ("config", "inbox", "archive", "data")}
