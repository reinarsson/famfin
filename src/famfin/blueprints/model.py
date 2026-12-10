"""Pydantic model for a versioned export blueprint (format: docs/blueprints.md).

Every model forbids unknown keys and hides input values in validation errors, so a message
never echoes data from a file.
"""

from __future__ import annotations

import codecs
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RecordType = Literal["transactions", "balances", "positions"]

ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

#: Canonical field names per record type (docs/blueprints.md).
CANONICAL_FIELDS: dict[str, tuple[str, ...]] = {
    "transactions": (
        "booking_date",
        "value_date",
        "amount",
        "currency",
        "original_amount",
        "original_currency",
        "description",
        "counterparty",
        "reference",
    ),
    "balances": ("as_of", "balance", "currency"),
    "positions": (
        "as_of",
        "symbol",
        "isin",
        "asset_class",
        "currency",
        "quantity",
        "price",
        "market_value",
        "cost_basis",
    ),
}

#: Canonical fields every blueprint must map for a record type.
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "transactions": ("booking_date", "amount", "currency"),
    "balances": ("as_of", "balance", "currency"),
    "positions": ("as_of", "symbol", "currency", "quantity", "price", "market_value"),
}

DATE_FIELDS = frozenset({"booking_date", "value_date", "as_of"})
DECIMAL_FIELDS = frozenset(
    {"amount", "original_amount", "balance", "quantity", "price", "market_value", "cost_basis"}
)

#: Simple ElementPath subset: tag names separated by "/", no predicates, wildcards or prefixes.
PATH_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*(/[A-Za-z_][A-Za-z0-9_.\-]*)*$")

_STRICT = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)


def _check_path(value: str | None) -> str | None:
    if value is not None and not PATH_PATTERN.match(value):
        raise ValueError("must be tag names separated by '/' (no predicates or wildcards)")
    return value


class BlueprintMeta(BaseModel):
    """Identity and metadata section (``[blueprint]``) of a blueprint TOML file."""

    model_config = _STRICT

    id: str
    version: Annotated[int, Field(ge=1)]
    kind: Literal["delimited", "xml"]
    source: str | None = None
    produces: Annotated[list[RecordType], Field(min_length=1)]
    description: str = ""
    status: Literal["draft", "approved"] = "draft"

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not ID_PATTERN.match(value):
            raise ValueError("must be lowercase letters, digits and hyphens")
        return value

    @field_validator("produces")
    @classmethod
    def _check_produces(cls, value: list[RecordType]) -> list[RecordType]:
        if len(set(value)) != len(value):
            raise ValueError("lists a record type more than once")
        return value


class Detect(BaseModel):
    """How to recognise a file (``[detect]``)."""

    model_config = _STRICT

    filename_glob: str = "*"
    encoding: str = "utf-8"
    header_contains: list[str] = []
    root_element: str | None = None
    required_paths: list[str] = []

    @field_validator("root_element", "required_paths", mode="before")
    @classmethod
    def _check_paths(cls, value: object) -> object:
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str):
                _check_path(item)
        return value

    @field_validator("encoding")
    @classmethod
    def _check_encoding(cls, value: str) -> str:
        try:
            codecs.lookup(value)
        except LookupError:
            raise ValueError("unknown encoding") from None
        return value


class Condition(BaseModel):
    """A row or record test: one locator and one of ``equals`` / ``is_empty``."""

    model_config = _STRICT

    column: str | None = None
    attribute: str | None = None
    path: str | None = None
    equals: str | None = None
    is_empty: bool | None = None

    @field_validator("path")
    @classmethod
    def _check_path_field(cls, value: str | None) -> str | None:
        return _check_path(value)

    @model_validator(mode="after")
    def _check(self) -> Condition:
        locators = [x for x in (self.column, self.attribute, self.path) if x is not None]
        if len(locators) != 1:
            raise ValueError("exactly one of column, attribute, path is required")
        if (self.equals is None) == (self.is_empty is None):
            raise ValueError("exactly one of equals, is_empty is required")
        return self


class Read(BaseModel):
    """Delimited-file reading options (``[read]``)."""

    model_config = _STRICT

    delimiter: str = ","
    quotechar: str = '"'
    header_row: Annotated[int, Field(ge=1)] = 1
    skip_rows_after_header: Annotated[int, Field(ge=0)] = 0
    skip_footer_rows: Annotated[int, Field(ge=0)] = 0
    decimal_separator: str = "."
    thousands_separator: str = ""
    date_format: str | None = None
    skip_rows_where: Condition | None = None

    @field_validator("delimiter", "quotechar", "decimal_separator")
    @classmethod
    def _one_char(cls, value: str) -> str:
        if len(value) != 1:
            raise ValueError("must be exactly one character")
        return value

    @field_validator("thousands_separator")
    @classmethod
    def _at_most_one_char(cls, value: str) -> str:
        if len(value) > 1:
            raise ValueError("must be at most one character")
        return value

    @model_validator(mode="after")
    def _check(self) -> Read:
        if self.delimiter == self.quotechar:
            raise ValueError("delimiter and quotechar must differ")
        if any(c in "\r\n" for c in self.delimiter + self.quotechar):
            raise ValueError("delimiter and quotechar must not be line breaks")
        if self.thousands_separator and self.thousands_separator == self.decimal_separator:
            raise ValueError("thousands_separator and decimal_separator must differ")
        if self.skip_rows_where is not None and self.skip_rows_where.column is None:
            raise ValueError("skip_rows_where: use column")
        return self


class FieldMapping(BaseModel):
    """Maps one canonical field to the file: exactly one source kind."""

    model_config = _STRICT

    column: str | None = None
    attribute: str | None = None
    path: str | None = None
    value: str | None = None
    debit_column: str | None = None
    credit_column: str | None = None
    sign: Literal["invert"] | None = None
    optional: bool = False
    date_format: str | None = None
    strip: bool = False
    default: str | None = None
    replace: dict[str, str] | None = None

    @field_validator("path")
    @classmethod
    def _check_path_field(cls, value: str | None) -> str | None:
        return _check_path(value)

    @model_validator(mode="after")
    def _check(self) -> FieldMapping:
        if (self.debit_column is None) != (self.credit_column is None):
            raise ValueError("debit_column and credit_column must be given together")
        sources = [x is not None for x in (self.column, self.attribute, self.path, self.value)] + [
            self.debit_column is not None
        ]
        if sum(sources) != 1:
            raise ValueError(
                "exactly one of column, attribute, path, value, debit_column+credit_column"
                " is required"
            )
        return self

    @property
    def source_kind(self) -> str:
        """Which source this mapping uses: column, attribute, path, value or debit_credit."""
        if self.column is not None:
            return "column"
        if self.attribute is not None:
            return "attribute"
        if self.path is not None:
            return "path"
        if self.value is not None:
            return "value"
        return "debit_credit"


class Account(BaseModel):
    """How to find the account (``[account]``)."""

    model_config = _STRICT

    column: str | None = None
    attribute: str | None = None
    container: str | None = None
    alias: str | None = None

    @field_validator("container")
    @classmethod
    def _check_container(cls, value: str | None) -> str | None:
        return _check_path(value)

    @model_validator(mode="after")
    def _check(self) -> Account:
        if sum(x is not None for x in (self.column, self.attribute, self.alias)) != 1:
            raise ValueError("exactly one of column, attribute, alias is required")
        if self.container is not None and self.attribute is None:
            raise ValueError("container is only used together with attribute")
        return self


class Section(BaseModel):
    """One record-type section: ``[transactions]``, ``[balances]`` or ``[positions]``."""

    model_config = _STRICT

    fields: dict[str, FieldMapping]
    container: str | None = None
    records: str | None = None
    container_fields: dict[str, FieldMapping] = {}
    skip_where: Condition | None = None
    take: Literal["last_row_per_day", "last_row"] | None = None

    @field_validator("container", "records")
    @classmethod
    def _check_paths(cls, value: str | None) -> str | None:
        return _check_path(value)


class Validate(BaseModel):
    """Checks that make silent misreads loud (``[validate]``)."""

    model_config = _STRICT

    min_rows: Annotated[int, Field(ge=0)] = 0
    required_fields: list[str] = []
    balance_continuity: bool = False
    currencies: list[str] = []


class Blueprint(BaseModel):
    """Versioned blueprint describing how to read one export format."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, populate_by_name=True)

    blueprint: BlueprintMeta
    detect: Detect
    read: Read | None = None
    account: Account
    transactions: Section | None = None
    balances: Section | None = None
    positions: Section | None = None
    validation: Annotated[Validate, Field(alias="validate")] = Validate()

    @property
    def id(self) -> str:
        """Blueprint format id."""
        return self.blueprint.id

    @property
    def version(self) -> int:
        """Blueprint version number."""
        return self.blueprint.version

    @property
    def kind(self) -> str:
        """File kind: 'delimited' or 'xml'."""
        return self.blueprint.kind

    @property
    def status(self) -> str:
        """Approval status: 'draft' or 'approved'."""
        return self.blueprint.status

    @property
    def read_options(self) -> Read:
        """The ``[read]`` section, or its defaults when absent."""
        return self.read or Read()

    def section(self, record_type: RecordType) -> Section | None:
        """Return the section for *record_type* ('transactions', 'balances', 'positions')."""
        found: Section | None = getattr(self, record_type)
        return found

    def sections(self) -> list[tuple[RecordType, Section]]:
        """Return the sections present, in ``produces`` order."""
        out: list[tuple[RecordType, Section]] = []
        for name in self.blueprint.produces:
            sec = self.section(name)
            if sec is not None:
                out.append((name, sec))
        return out

    @model_validator(mode="after")
    def _cross_check(self) -> Blueprint:
        problems = self._problems()
        if problems:
            raise ValueError("\n".join(problems))
        return self

    def _problems(self) -> list[str]:
        problems: list[str] = []
        kind = self.kind
        produces = set(self.blueprint.produces)
        names: tuple[RecordType, ...] = ("transactions", "balances", "positions")
        for name in names:
            present = self.section(name) is not None
            if name in produces and not present:
                problems.append(f"[{name}] section: required because it is listed in produces")
            if present and name not in produces:
                problems.append(f"[{name}] section: present but not listed in produces")
        rules = self.validation
        if rules.balance_continuity:
            if self.transactions is None or self.balances is None:
                problems.append("[validate] balance_continuity: needs transactions and balances")
            elif self.balances.take is None:
                problems.append(
                    "[validate] balance_continuity: requires take on [balances] "
                    "(file order must be oldest first)"
                )
        self._check_kind(kind, problems)
        for name, sec in self.sections():
            self._check_section(name, sec, kind, problems)
        allowed = {f for n in produces for f in CANONICAL_FIELDS[n]}
        for field_name in self.validation.required_fields:
            if field_name not in allowed:
                problems.append(
                    f"[validate] required_fields: {field_name!r} is not a canonical field"
                    " of any produced record type"
                )
        return problems

    def _check_kind(self, kind: str, problems: list[str]) -> None:
        det, acc = self.detect, self.account
        if kind == "delimited":
            if det.root_element is not None or det.required_paths:
                problems.append("[detect] root_element: only valid for kind xml")
            if acc.attribute is not None:
                problems.append("[account] attribute: only valid for kind xml")
        else:
            if self.read is not None:
                problems.append("[read] section: only valid for kind delimited")
            if det.header_contains:
                problems.append("[detect] header_contains: only valid for kind delimited")
            if det.root_element is None:
                problems.append("[detect] root_element: required for kind xml")
            if acc.column is not None:
                problems.append("[account] column: only valid for kind delimited")
            if acc.attribute is not None and acc.container is None:
                problems.append("[account] container: required with attribute for kind xml")

    def _check_section(self, name: str, sec: Section, kind: str, problems: list[str]) -> None:
        if kind == "delimited":
            for key in ("container", "records"):
                if getattr(sec, key) is not None:
                    problems.append(f"[{name}] {key}: only valid for kind xml")
            if sec.container_fields:
                problems.append(f"[{name}] container_fields: only valid for kind xml")
            if sec.take is not None and name != "balances":
                problems.append(f"[{name}] take: only valid for balances")
            if sec.skip_where and sec.skip_where.column is None:
                problems.append(f"[{name}] skip_where: use column for kind delimited")
        else:
            if sec.container is None:
                problems.append(f"[{name}] container: required for kind xml")
            if sec.records is None:
                problems.append(f"[{name}] records: required for kind xml")
            if sec.take is not None:
                problems.append(f"[{name}] take: only valid for kind delimited")
            if sec.skip_where and sec.skip_where.column is not None:
                problems.append(f"[{name}] skip_where: use attribute or path for kind xml")
            acc = self.account
            if acc.attribute is not None and sec.container != acc.container:
                problems.append(f"[{name}] container: must equal [account] container")
        canonical = CANONICAL_FIELDS[name]
        allowed_sources = (
            {"column", "debit_credit", "value"}
            if kind == "delimited"
            else {"attribute", "path", "value"}
        )
        for table, mappings in (("fields", sec.fields), ("container_fields", sec.container_fields)):
            for field_name, mapping in mappings.items():
                where = f"[{name}.{table}] {field_name}"
                if field_name not in canonical:
                    problems.append(f"{where}: not a canonical field of {name}")
                    continue
                if mapping.source_kind not in allowed_sources:
                    problems.append(f"{where}: {mapping.source_kind} is not valid for kind {kind}")
                if mapping.source_kind == "debit_credit" and field_name != "amount":
                    problems.append(f"{where}: debit_column and credit_column only map amount")
                if mapping.sign is not None and field_name not in DECIMAL_FIELDS:
                    problems.append(f"{where}: sign only applies to number fields")
        for field_name in sec.container_fields:
            if field_name in sec.fields:
                problems.append(
                    f"[{name}] {field_name}: mapped in both fields and container_fields"
                )
        mapped = set(sec.fields) | set(sec.container_fields)
        for field_name in REQUIRED_FIELDS[name]:
            if field_name not in mapped:
                problems.append(f"[{name}.fields] {field_name}: required field is not mapped")
        if "original_amount" in mapped and "original_currency" not in mapped:
            problems.append(f"[{name}.fields] original_currency: required with original_amount")
