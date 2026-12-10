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
        self._ledger = ledger

    def account_aliases(self) -> dict[str, str]:
        """Return a mapping of stored account id to alias."""
        return {a.id: a.alias for a in self._ledger.accounts()}

    def positions(
        self,
        as_of: date | None = None,
        account_alias: str | None = None,
    ) -> list[PositionSnapshot]:
        """Return position snapshots, optionally filtered.

        Args:
            as_of: Show positions as of this date (latest if None).
            account_alias: Restrict to this account alias (all if None).

        Raises:
            ValueError: If *account_alias* matches no stored account.
        """
        if account_alias is None:
            return self._ledger.get_positions(as_of=as_of)
        ids = [a.id for a in self._ledger.accounts() if a.alias == account_alias]
        if not ids:
            raise ValueError(f"no account with alias '{account_alias}'")
        found: list[PositionSnapshot] = []
        for account_id in ids:
            found.extend(self._ledger.get_positions(as_of=as_of, account_id=account_id))
        return found
