"""TOML config loader: famfin.toml and category files."""

from __future__ import annotations

from pathlib import Path

from famfin.domain.model import Account, Source


class FamfinConfig:
    """Parsed famfin configuration loaded from the home's config/ directory.

    Args:
        home: Root famfin home directory.
    """

    def __init__(self, home: Path) -> None:
        """Load configuration from ``<home>/config/``.

        Args:
            home: Root famfin home directory containing config/.

        Raises:
            FileNotFoundError: If famfin.toml is missing.
            ValueError: If the config is invalid.
        """
        raise NotImplementedError

    @property
    def base_currency(self) -> str:
        """ISO 4217 base currency for reporting."""
        raise NotImplementedError

    @property
    def blueprint_dirs(self) -> list[Path]:
        """Additional directories to search for blueprints."""
        raise NotImplementedError

    @property
    def sources(self) -> list[Source]:
        """All configured sources across category files."""
        raise NotImplementedError

    def accounts_for_source(self, source_id: str) -> list[Account]:
        """Return accounts configured for *source_id*.

        Args:
            source_id: Source identifier to look up.
        """
        raise NotImplementedError
