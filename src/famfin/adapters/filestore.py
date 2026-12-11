from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

_CHUNK = 1024 * 1024


class FilesystemStore:
    def __init__(self, home: Path) -> None:
        self._inbox = home / "inbox"
        self._archive = home / "archive"

    def list_inbox(self) -> list[Path]:
        if not self._inbox.is_dir():
            return []
        return sorted(p for p in self._inbox.iterdir() if p.is_file())

    def archive(self, path: Path, source_id: str, year: int) -> Path:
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
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
        return digest.hexdigest()
