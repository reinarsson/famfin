"""ImportService: orchestrates the full import pipeline for one file."""

from __future__ import annotations

from pathlib import Path

from famfin.domain.model import ImportBatch
from famfin.ports import AccountResolver, BlueprintStore, FileStore, LedgerRepository, Parser


class ImportService:
    """Orchestrates detect → parse → validate → save → archive for one file.

    Args:
        file_store: Inbox and archive operations.
        blueprint_store: Blueprint detection and loading.
        parsers: Available parsers, keyed by blueprint kind.
        ledger: Persistence for domain records.
        resolver: Account identifier resolution.
    """

    def __init__(
        self,
        file_store: FileStore,
        blueprint_store: BlueprintStore,
        parsers: list[Parser],
        ledger: LedgerRepository,
        resolver: AccountResolver,
    ) -> None:
        """Wire up the import pipeline.

        Args:
            file_store: Inbox and archive operations.
            blueprint_store: Blueprint detection and loading.
            parsers: Available parsers, keyed by blueprint kind.
            ledger: Persistence for domain records.
            resolver: Account identifier resolution.
        """
        raise NotImplementedError

    def import_file(self, path: Path, force_blueprint: str | None = None) -> ImportBatch:
        """Import one file and return the resulting ImportBatch.

        Args:
            path: Path to the file to import.
            force_blueprint: Optional ``id@version`` string to override detection.

        Returns:
            The ImportBatch record for this import.

        Raises:
            ValueError: If no blueprint matches and none is forced.
        """
        raise NotImplementedError

    def import_inbox(self) -> list[ImportBatch]:
        """Import every file in the inbox and return the resulting batches."""
        raise NotImplementedError
