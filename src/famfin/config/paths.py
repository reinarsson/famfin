"""famfin home directory resolution and safety guard."""

from __future__ import annotations

from pathlib import Path


def resolve_home() -> Path:
    """Return the famfin home directory.

    Uses the ``FAMFIN_HOME`` environment variable when set; otherwise falls
    back to ``platformdirs.user_data_dir("famfin", appauthor=False)``.

    Returns:
        The resolved home directory path (not guaranteed to exist).
    """
    raise NotImplementedError


def guard_home(home: Path) -> None:
    """Raise an error if *home* is inside a git working tree.

    Args:
        home: Directory to check.

    Raises:
        ValueError: If *home* is inside a git working tree.
    """
    raise NotImplementedError


def home_layout(home: Path) -> dict[str, Path]:
    """Return the standard sub-directory layout for *home*.

    Args:
        home: Root famfin home directory.

    Returns:
        Mapping of name to path: config, inbox, archive, data.
    """
    raise NotImplementedError
