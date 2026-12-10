"""Filesystem FileStore adapter: inbox listing, SHA-256 hashing, archiving."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

_CHUNK = 1024 * 1024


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
        self._inbox = home / "inbox"
        self._archive = home / "archive"

    def list_inbox(self) -> list[Path]:
        """Return all regular files currently in ``<home>/inbox/``, sorted by name."""
        if not self._inbox.is_dir():
            return []
        return sorted(p for p in self._inbox.iterdir() if p.is_file())

    def archive(self, path: Path, source_id: str, year: int) -> Path:
        """Move *path* to ``<home>/archive/<source_id>/<year>/`` without overwriting.

        On a name clash a numeric suffix is added before the extension.

        Args:
            path: File to archive.
            source_id: Source id for the archive sub-directory.
            year: Year for the archive sub-directory.

        Returns:
            The new location of the file.
        """
        target_dir = self._archive / source_id / str(year)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / path.name
        counter = 1
        while target.exists():
            target = target_dir / f"{path.stem}-{counter}{path.suffix}"
            counter += 1
        shutil.move(str(path), target)
        return target

    def sha256(self, path: Path) -> str:
        """Return the hex SHA-256 digest of *path*, read in chunks.

        Args:
            path: File to hash.
        """
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
        return digest.hexdigest()
