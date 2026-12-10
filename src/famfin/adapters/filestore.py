"""Filesystem FileStore adapter: inbox listing, SHA-256 hashing, archiving."""

from __future__ import annotations

from pathlib import Path


class FilesystemStore:
    """FileStore implementation that operates on a famfin home directory.

    Args:
        home: Root famfin home directory.
    """

    def __init__(self, home: Path) -> None:
        """Initialise with the famfin home directory.

        Args:
            home: Root famfin home directory containing inbox/ and archive/.
        """
        raise NotImplementedError

    def list_inbox(self) -> list[Path]:
        """Return all files currently in ``<home>/inbox/``."""
        raise NotImplementedError

    def archive(self, path: Path, source_id: str, year: int) -> Path:
        """Move *path* to ``<home>/archive/<source_id>/<year>/``.

        Args:
            path: File to archive (must be inside inbox/).
            source_id: Source id for the archive sub-directory.
            year: Year for the archive sub-directory.
        """
        raise NotImplementedError

    def sha256(self, path: Path) -> str:
        """Return the hex SHA-256 digest of *path*.

        Args:
            path: File to hash.
        """
        raise NotImplementedError
