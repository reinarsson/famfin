"""ConfigAccountResolver: resolves export account identifiers to configured accounts."""

from __future__ import annotations

from collections.abc import Sequence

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

    def candidate_sources(self, blueprint_id: str, declared_source: str | None) -> list[str]:
        """Return the configured sources a file read with *blueprint_id* may belong to.

        Args:
            blueprint_id: Id of the blueprint that read the file.
            declared_source: The blueprint's own ``source``, if it declares one.

        Returns:
            Ids of the sources whose ``blueprints`` list contains *blueprint_id*; only
            *declared_source* when it is among them.
        """
        listed = [s.id for s in self._config.sources if blueprint_id in s.blueprints]
        if declared_source is not None and declared_source in listed:
            return [declared_source]
        return listed

    def resolve(self, source_ids: Sequence[str], raw_identifier: str) -> Account | None:
        """Return the single account of *source_ids* whose ``match`` suffix ends *raw_identifier*.

        Args:
            source_ids: Candidate source ids.
            raw_identifier: Identifier read from the file (never logged).

        Returns:
            The account, or None when nothing matches or several accounts match (ambiguous).
        """
        found = [
            account
            for source_id in source_ids
            for account in self._config.accounts_for_source(source_id)
            if (suffix := self._config.match_suffix(account.id)) and raw_identifier.endswith(suffix)
        ]
        return found[0] if len(found) == 1 else None

    def resolve_alias(self, source_ids: Sequence[str], alias: str) -> Account | None:
        """Return the single account of *source_ids* with this fixed *alias*, or None.

        Args:
            source_ids: Candidate source ids.
            alias: Alias declared by the blueprint's ``[account]`` section.
        """
        found = [
            a
            for source_id in source_ids
            for a in self._config.accounts_for_source(source_id)
            if a.alias == alias
        ]
        return found[0] if len(found) == 1 else None
