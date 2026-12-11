from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from famfin.ports import InboxError

_CHUNK = 1024 * 1024


class FilesystemStore:
    def __init__(self, inbox: Path, archive: Path, inbox_label: str | None = None) -> None:
        self._inbox = inbox
        self._inbox_label = inbox_label or str(inbox)
        self._archive = archive

    def list_inbox(self) -> list[Path]:
        if not self._inbox.is_dir():
            return []
        try:
            return sorted(p for p in self._inbox.iterdir() if p.is_file())
        except OSError as exc:
            raise InboxError(
                f"the inbox '{self._inbox_label}' cannot be listed ({type(exc).__name__})"
            ) from None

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
