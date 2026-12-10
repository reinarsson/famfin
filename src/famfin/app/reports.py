"""ReportService: query and format data for the CLI and web UI."""

from __future__ import annotations

from datetime import date

from famfin.domain.model import PositionSnapshot
from famfin.ports import LedgerRepository


class ReportService:
    """Provides read-only views over the ledger for reporting.

    Args:
        ledger: Repository to query.
    """

    def __init__(self, ledger: LedgerRepository) -> None:
        """Initialise with a ledger repository.

        Args:
            ledger: Repository to query.
        """
        raise NotImplementedError

    def positions(
        self,
        as_of: date | None = None,
        account_alias: str | None = None,
    ) -> list[PositionSnapshot]:
        """Return position snapshots, optionally filtered.

        Args:
            as_of: Show positions as of this date (latest if None).
            account_alias: Restrict to this account alias (all if None).
        """
        raise NotImplementedError
