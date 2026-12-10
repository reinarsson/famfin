"""ConfigAccountResolver: resolves export account identifiers to configured accounts."""

from __future__ import annotations

from famfin.config.loader import FamfinConfig
from famfin.domain.model import Account


class ConfigAccountResolver:
    """AccountResolver backed by the accounts in the famfin configuration.

    Args:
        config: Loaded famfin configuration.
    """

    def __init__(self, config: FamfinConfig) -> None:
        """Keep the configuration to look accounts up in.

        Args:
            config: Loaded famfin configuration.
        """
        self._config = config

    def resolve(self, source_id: str, raw_identifier: str) -> Account | None:
        """Return the account of *source_id* whose ``match`` suffix ends *raw_identifier*.

        Args:
            source_id: Source the blueprint belongs to.
            raw_identifier: Identifier read from the file (never logged).

        Returns:
            The account, or None when nothing matches or several accounts match (ambiguous).
        """
        found = [
            account
            for account in self._config.accounts_for_source(source_id)
            if (suffix := self._config.match_suffix(account.id)) and raw_identifier.endswith(suffix)
        ]
        return found[0] if len(found) == 1 else None

    def resolve_alias(self, source_id: str, alias: str) -> Account | None:
        """Return the account of *source_id* with this fixed *alias*, or None.

        Args:
            source_id: Source the blueprint belongs to.
            alias: Alias declared by the blueprint's ``[account]`` section.
        """
        found = [a for a in self._config.accounts_for_source(source_id) if a.alias == alias]
        return found[0] if len(found) == 1 else None
