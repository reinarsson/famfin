"""Blueprint TOML loader: discovers and loads blueprints from configured directories."""

from __future__ import annotations

from pathlib import Path

from famfin.blueprints.model import Blueprint


class BlueprintLoader:
    """Loads Blueprint objects from TOML files in configured directories."""

    def __init__(self, dirs: list[Path]) -> None:
        """Initialise the loader with a list of directories to search.

        Args:
            dirs: Directories to scan for ``<id>@<version>.toml`` files.
        """
        raise NotImplementedError

    def list_blueprints(self) -> list[tuple[str, int]]:
        """Return (blueprint_id, version) pairs for all discovered blueprints."""
        raise NotImplementedError

    def load(self, blueprint_id: str, version: int) -> Blueprint:
        """Load a specific blueprint by id and version.

        Args:
            blueprint_id: The format id.
            version: The blueprint version.

        Raises:
            KeyError: If the blueprint is not found.
        """
        raise NotImplementedError

    def detect(self, path: Path) -> Blueprint | None:
        """Return the newest matching blueprint for *path*, or None.

        Args:
            path: File to match against blueprint detection rules.
        """
        raise NotImplementedError
