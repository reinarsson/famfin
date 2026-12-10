"""TOML config loader: famfin.toml and category files."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from famfin.domain.model import Account, Source, SourceCategory

_STRICT = ConfigDict(extra="forbid", hide_input_in_errors=True)
_CURRENCY = r"^[A-Z]{3}$"
_SUPPORTED_SCHEMA = 1

# Category file name -> default category. other.toml may override per source.
_CATEGORY_FILES: dict[str, SourceCategory] = {
    "banks.toml": SourceCategory.BANK,
    "cards.toml": SourceCategory.CARD,
    "investments.toml": SourceCategory.BROKER,
    "other.toml": SourceCategory.REFERENCE_DATA,
}
_OTHER_CATEGORIES = (
    SourceCategory.RECEIPTS,
    SourceCategory.REFERENCE_DATA,
    SourceCategory.PAYMENT_ACCOUNT,
)
_KIND_BY_CATEGORY: dict[SourceCategory, str] = {
    SourceCategory.BANK: "bank",
    SourceCategory.CARD: "card",
    SourceCategory.BROKER: "brokerage",
    SourceCategory.PAYMENT_ACCOUNT: "payment",
}


class ConfigError(ValueError):
    """Invalid configuration. The message names file, section and field, never values."""


class _Household(BaseModel):
    model_config = _STRICT

    members: list[str] = Field(min_length=1)


class _FamfinToml(BaseModel):
    model_config = _STRICT

    schema_version: int
    base_currency: str = Field(pattern=_CURRENCY)
    blueprint_dirs: list[str] = Field(default_factory=list)
    household: _Household


class _AccountToml(BaseModel):
    model_config = _STRICT

    alias: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    currency: str = Field(pattern=_CURRENCY)
    match: str = Field(min_length=1)
    kind: str | None = None


class _SourceToml(BaseModel):
    model_config = _STRICT

    name: str = Field(min_length=1)
    country: str = Field(pattern=r"^[A-Z]{2}$")
    blueprints: list[str] = Field(default_factory=list)
    category: str | None = None
    accounts: list[_AccountToml] = Field(default_factory=list)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _format_errors(file: str, section: str, exc: ValidationError, prefix: tuple[Any, ...]) -> str:
    """Format pydantic errors as ``file: [section] field: message`` (no input values)."""
    lines = []
    for err in exc.errors(include_input=False, include_url=False, include_context=False):
        loc = prefix + tuple(err["loc"])
        field = ".".join(str(p) for p in loc) or "(root)"
        lines.append(f"{file}: [{section}] {field}: {err['msg']}")
    return "\n".join(lines)


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name}: [file] syntax: {exc}") from None


class FamfinConfig:
    """Parsed famfin configuration loaded from the home's config/ directory.

    Args:
        home: Root famfin home directory.
    """

    def __init__(self, home: Path) -> None:
        """Load configuration from ``<home>/config/``.

        Args:
            home: Root famfin home directory containing config/.

        Raises:
            FileNotFoundError: If famfin.toml is missing.
            ConfigError: If the config is invalid (a ValueError naming file, section, field).
        """
        config_dir = home / "config"
        main_path = config_dir / "famfin.toml"
        if not main_path.is_file():
            raise FileNotFoundError("config/famfin.toml not found; run `famfin init`")
        try:
            main = _FamfinToml.model_validate(_read_toml(main_path))
        except ValidationError as exc:
            raise ConfigError(_format_errors("famfin.toml", "root", exc, ())) from None
        if main.schema_version != _SUPPORTED_SCHEMA:
            raise ConfigError("famfin.toml: [root] schema_version: unsupported version")
        self._base_currency = main.base_currency
        self._members = tuple(main.household.members)
        self._blueprint_dirs = [
            (config_dir / d).resolve() if not Path(d).is_absolute() else Path(d)
            for d in main.blueprint_dirs
        ]
        self._sources: list[Source] = []
        self._accounts: dict[str, list[Account]] = {}
        self._match: dict[str, str] = {}
        self._file_of: dict[str, str] = {}
        for file_name, default_category in _CATEGORY_FILES.items():
            path = config_dir / file_name
            if path.is_file():
                self._load_category_file(path, default_category)

    def _load_category_file(self, path: Path, default_category: SourceCategory) -> None:
        file = path.name
        for source_id, table in _read_toml(path).items():
            if not isinstance(table, dict):
                raise ConfigError(f"{file}: [{source_id}] (table): expected a table per source")
            try:
                model = _SourceToml.model_validate(table)
            except ValidationError as exc:
                raise ConfigError(_format_errors(file, source_id, exc, ())) from None
            category = self._category(file, source_id, model, default_category)
            if source_id in self._accounts:
                raise ConfigError(f"{file}: [{source_id}] (table): duplicate source id")
            accounts: list[Account] = []
            for index, acc in enumerate(model.accounts):
                where = f"{file}: [{source_id}] accounts.{index}"
                if acc.owner not in self._members:
                    raise ConfigError(f"{where}.owner: not listed in household.members")
                slug = _slug(acc.alias)
                if not slug:
                    raise ConfigError(f"{where}.alias: must contain letters or digits")
                account_id = f"{source_id}-{slug}"
                if any(a.id == account_id for a in accounts):
                    raise ConfigError(f"{where}.alias: duplicate account alias in source")
                for other_source, others in self._accounts.items():
                    if any(a.id == account_id for a in others):
                        raise ConfigError(
                            f"{where}: account id '{account_id}' already used by "
                            f"[{other_source}] in {self._file_of[other_source]}"
                        )
                accounts.append(
                    Account(
                        id=account_id,
                        source_id=source_id,
                        alias=acc.alias,
                        owner=acc.owner,
                        currency=acc.currency,
                        kind=acc.kind or _KIND_BY_CATEGORY.get(category, "other"),
                    )
                )
                self._match[account_id] = acc.match
            self._accounts[source_id] = accounts
            self._file_of[source_id] = file
            self._sources.append(
                Source(
                    id=source_id,
                    name=model.name,
                    category=category,
                    country=model.country,
                    blueprints=tuple(model.blueprints),
                )
            )

    @staticmethod
    def _category(
        file: str, source_id: str, model: _SourceToml, default: SourceCategory
    ) -> SourceCategory:
        if model.category is None:
            return default
        if file != "other.toml":
            raise ConfigError(f"{file}: [{source_id}] category: only allowed in other.toml")
        for category in _OTHER_CATEGORIES:
            if model.category == category.value:
                return category
        raise ConfigError(
            f"{file}: [{source_id}] category: must be 'receipts', "
            "'reference_data' or 'payment_account'"
        )

    @property
    def base_currency(self) -> str:
        """ISO 4217 base currency for reporting."""
        return self._base_currency

    @property
    def members(self) -> tuple[str, ...]:
        """Household member ids."""
        return self._members

    @property
    def blueprint_dirs(self) -> list[Path]:
        """Additional directories to search for blueprints (absolute)."""
        return list(self._blueprint_dirs)

    @property
    def sources(self) -> list[Source]:
        """All configured sources across category files."""
        return list(self._sources)

    @property
    def accounts(self) -> list[Account]:
        """All configured accounts across sources."""
        return [a for accounts in self._accounts.values() for a in accounts]

    def accounts_for_source(self, source_id: str) -> list[Account]:
        """Return accounts configured for *source_id*.

        Args:
            source_id: Source identifier to look up.
        """
        return list(self._accounts.get(source_id, []))

    def match_suffix(self, account_id: str) -> str | None:
        """Return the configured identifier suffix of an account, or None if unknown.

        Args:
            account_id: Account id (``<source_id>-<alias slug>``).
        """
        return self._match.get(account_id)
