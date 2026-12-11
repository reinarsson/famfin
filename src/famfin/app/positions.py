from __future__ import annotations

from datetime import date

from famfin.domain.model import PositionSnapshot
from famfin.ports import LedgerRepository


# Needs only the ledger: listing positions converts nothing, so no FX rates or config are required.
class PositionListing:
    def __init__(self, ledger: LedgerRepository) -> None:
        self._ledger = ledger

    def account_aliases(self) -> dict[str, str]:
        return {a.id: a.alias for a in self._ledger.accounts()}

    def positions(
        self,
        as_of: date | None = None,
        account_alias: str | None = None,
    ) -> list[PositionSnapshot]:
        if account_alias is None:
            return self._ledger.get_positions(as_of=as_of)
        ids = [a.id for a in self._ledger.accounts() if a.alias == account_alias]
        if not ids:
            raise ValueError(f"no account with alias '{account_alias}'")
        found: list[PositionSnapshot] = []
        for account_id in ids:
            found.extend(self._ledger.get_positions(as_of=as_of, account_id=account_id))
        return found
