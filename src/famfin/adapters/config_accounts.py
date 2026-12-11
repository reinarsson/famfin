from __future__ import annotations

from collections.abc import Sequence

from famfin.config.loader import FamfinConfig
from famfin.domain.model import Account


class ConfigAccountResolver:
    def __init__(self, config: FamfinConfig) -> None:
        self._config = config

    def candidate_sources(self, blueprint_id: str, declared_source: str | None) -> list[str]:
        listed = [s.id for s in self._config.sources if blueprint_id in s.blueprints]
        if declared_source is not None and declared_source in listed:
            return [declared_source]
        return listed

    # The raw identifier is never printed, logged or stored; see docs/SPEC.md "Import flow" and S5.
    def resolve(self, source_ids: Sequence[str], raw_identifier: str) -> Account | None:
        found = [
            account
            for source_id in source_ids
            for account in self._config.accounts_for_source(source_id)
            if (suffix := self._config.match_suffix(account.id)) and raw_identifier.endswith(suffix)
        ]
        return found[0] if len(found) == 1 else None

    def resolve_alias(self, source_ids: Sequence[str], alias: str) -> Account | None:
        found = [
            a
            for source_id in source_ids
            for a in self._config.accounts_for_source(source_id)
            if a.alias == alias
        ]
        return found[0] if len(found) == 1 else None
