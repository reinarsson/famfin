from __future__ import annotations

import re
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from famfin.domain.model import JOINT_OWNER, Account, Source, SourceCategory, joint_share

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


# Messages never echo configuration values; see docs/SPEC.md S5.
class ConfigError(ValueError): ...


class _Household(BaseModel):
    model_config = _STRICT

    members: list[str] = Field(min_length=1)


class _FamfinToml(BaseModel):
    model_config = _STRICT

    schema_version: int
    base_currency: str = Field(pattern=_CURRENCY)
    blueprint_dirs: list[str] = Field(default_factory=list)
    # Raw on purpose: a wrong shape must fail only inbox imports (docs/SPEC.md Configuration).
    inbox: object = None
    household: _Household


class _AccountToml(BaseModel):
    model_config = _STRICT

    alias: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    currency: str = Field(pattern=_CURRENCY)
    match: str = Field(min_length=1)
    kind: str | None = None
    share: Decimal | None = None

    # A TOML number is read through its text (0.3 means exactly 0.3, never a binary float); a
    # string is accepted too. Booleans and non-finite values are rejected. See docs/SPEC.md.
    @field_validator("share", mode="before")
    @classmethod
    def _share_from_text(cls, value: object) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            raise ValueError("must be a number or a decimal string")
        try:
            share = Decimal(str(value))
        except InvalidOperation:
            raise ValueError("must be a number or a decimal string") from None
        if not share.is_finite() or not Decimal(0) < share <= Decimal(1):
            raise ValueError("must be greater than 0 and at most 1")
        return share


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
    def __init__(self, home: Path) -> None:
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
        if JOINT_OWNER in self._members:
            raise ConfigError("famfin.toml: [household] members: 'joint' is a reserved name")
        self._blueprint_dirs = [
            (config_dir / d).resolve() if not Path(d).is_absolute() else Path(d)
            for d in main.blueprint_dirs
        ]
        self._configured_inbox = main.inbox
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
                if acc.owner != JOINT_OWNER and acc.owner not in self._members:
                    raise ConfigError(
                        f"{where}.owner: not listed in household.members and not 'joint'"
                    )
                if acc.share is not None and acc.owner != JOINT_OWNER:
                    raise ConfigError(f"{where}.share: only allowed when owner is 'joint'")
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
                        share=self._share(acc),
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
    def _share(acc: _AccountToml) -> Decimal | None:
        if acc.owner != JOINT_OWNER:
            return None
        return joint_share(acc.share)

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
        return self._base_currency

    @property
    def members(self) -> tuple[str, ...]:
        return self._members

    @property
    def blueprint_dirs(self) -> list[Path]:
        return list(self._blueprint_dirs)

    @property
    def configured_inbox(self) -> object:
        return self._configured_inbox

    @property
    def sources(self) -> list[Source]:
        return list(self._sources)

    @property
    def accounts(self) -> list[Account]:
        return [a for accounts in self._accounts.values() for a in accounts]

    def accounts_for_source(self, source_id: str) -> list[Account]:
        return list(self._accounts.get(source_id, []))

    def match_suffix(self, account_id: str) -> str | None:
        return self._match.get(account_id)
