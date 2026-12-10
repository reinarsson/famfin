"""Delimited-file interpreter (CSV, TSV): applies a blueprint to a delimited export."""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from pathlib import Path
from typing import Any

from famfin.blueprints.model import Blueprint, Condition, FieldMapping, RecordType, Section
from famfin.blueprints.records import (
    AccountKeys,
    FieldError,
    asset_class_warning,
    build,
    clean,
    convert,
    parse_decimal,
)
from famfin.blueprints.validation import validate_result
from famfin.ports import ParseResult


def read_rows(path: Path, blueprint: Blueprint) -> list[list[str]]:
    """Decode *path* with the blueprint's encoding and split it into CSV rows.

    Args:
        path: File to read.
        blueprint: Blueprint with ``[detect] encoding`` and ``[read]`` options.

    Raises:
        ValueError: If the file cannot be decoded; the message has no file content.
    """
    opts = blueprint.read_options
    try:
        text = path.read_bytes().decode(blueprint.detect.encoding)
    except UnicodeDecodeError:
        raise ValueError(
            f"{blueprint.id}@{blueprint.version}: file cannot be decoded as "
            f"{blueprint.detect.encoding}"
        ) from None
    text = text.removeprefix("﻿")
    try:
        return list(
            csv.reader(
                io.StringIO(text, newline=""), delimiter=opts.delimiter, quotechar=opts.quotechar
            )
        )
    except csv.Error as exc:
        raise ValueError(
            f"{blueprint.id}@{blueprint.version}: malformed delimited file: {exc}"
        ) from None


class DelimitedParser:
    """Parses delimited export files according to a blueprint."""

    def can_parse(self, blueprint: Blueprint) -> bool:
        """Return True for blueprints with kind='delimited'.

        Args:
            blueprint: Blueprint to check.
        """
        return blueprint.kind == "delimited"

    def parse(self, path: Path, blueprint: Blueprint) -> ParseResult:
        """Parse *path* as a delimited file using *blueprint*.

        Args:
            path: Path to the delimited file.
            blueprint: Blueprint describing the format.

        Raises:
            ValueError: If the file fails validation rules. Messages name the blueprint,
                section, row number and field, never a cell value.
        """
        label = f"{blueprint.id}@{blueprint.version}"
        opts = blueprint.read_options
        rows = read_rows(path, blueprint)
        if len(rows) < opts.header_row:
            raise ValueError(f"{label}: file has no header row")
        header = [cell.strip() for cell in rows[opts.header_row - 1]]
        first = opts.header_row + opts.skip_rows_after_header
        while rows and all(cell.strip() == "" for cell in rows[-1]):
            rows.pop()  # trailing empty rows are not footer rows
        last = len(rows) - opts.skip_footer_rows
        numbered = [(i + 1, rows[i]) for i in range(first, max(first, last)) if rows[i]]
        keys = AccountKeys(blueprint.account.alias)
        result = ParseResult()
        for name, section in blueprint.sections():
            records = self._section(
                label, name, section, blueprint, header, numbered, keys, result.warnings
            )
            getattr(result, name).extend(records)
        result.account_identifiers = keys.identifiers()
        result.account_aliases = keys.aliases()
        validate_result(blueprint, result)
        return result

    def _section(
        self,
        label: str,
        name: RecordType,
        section: Section,
        blueprint: Blueprint,
        header: list[str],
        numbered: list[tuple[int, list[str]]],
        keys: AccountKeys,
        warnings: list[str],
    ) -> list[Any]:
        opts = blueprint.read_options
        index: dict[str, int] = {}
        for pos, title in enumerate(header):
            index.setdefault(title, pos)

        def need(column: str, what: str, optional: bool = False) -> int | None:
            if column in index:
                return index[column]
            if optional:
                return None
            raise ValueError(f"{label}: [{name}] {what}: column not found in the header row")

        for field_name, mapping in section.fields.items():
            for col in (mapping.column, mapping.debit_column, mapping.credit_column):
                if col is not None:
                    need(col, f"field {field_name}", mapping.optional)
        if blueprint.account.column is not None:
            need(blueprint.account.column, "account")
        for cond in (opts.skip_rows_where, section.skip_where):
            if cond is not None and cond.column is not None:
                need(cond.column, "skip condition")

        out: list[tuple[str, int, Any]] = []
        for number, row in numbered:
            if _skipped(opts.skip_rows_where, index, row) or _skipped(
                section.skip_where, index, row
            ):
                continue
            try:
                key = self._key(blueprint, index, row, keys)
                values = {
                    field_name: _value(field_name, mapping, index, row, blueprint)
                    for field_name, mapping in section.fields.items()
                }
                record = build(name, values, key)
                if name == "positions":
                    warning = asset_class_warning(label, number, values)
                    if warning:
                        warnings.append(warning)
            except FieldError as exc:
                raise ValueError(f"{label}: [{name}] row {number}: {exc}") from None
            out.append((key, number, record))
        return [rec for _, _, rec in _take(name, section, out)]

    @staticmethod
    def _key(blueprint: Blueprint, index: dict[str, int], row: list[str], keys: AccountKeys) -> str:
        column = blueprint.account.column
        if column is None:
            return keys.key_for("")
        ident = _cell(index, row, column).strip()
        if not ident:
            raise FieldError("field account: identifier is empty")
        return keys.key_for(ident)


def _cell(index: dict[str, int], row: list[str], column: str) -> str:
    pos = index.get(column)
    if pos is None or pos >= len(row):
        return ""
    return row[pos]


def _skipped(cond: Condition | None, index: dict[str, int], row: list[str]) -> bool:
    if cond is None or cond.column is None:
        return False
    cell = _cell(index, row, cond.column)
    if cond.is_empty is not None:
        return (cell.strip() == "") == cond.is_empty
    return cell.strip() == cond.equals


def _value(
    field_name: str,
    mapping: FieldMapping,
    index: dict[str, int],
    row: list[str],
    blueprint: Blueprint,
) -> Any:
    opts = blueprint.read_options
    try:
        if mapping.source_kind == "debit_credit":
            return _debit_credit(field_name, mapping, index, row, blueprint)
        if mapping.source_kind == "value":
            raw: str | None = mapping.value
        else:
            assert mapping.column is not None
            raw = _cell(index, row, mapping.column) if mapping.column in index else None
        return convert(
            field_name,
            mapping,
            clean(mapping, raw),
            date_format=opts.date_format,
            decimal_separator=opts.decimal_separator,
            thousands_separator=opts.thousands_separator,
        )
    except FieldError as exc:
        raise FieldError(f"field {field_name}: {exc}") from None


def _debit_credit(
    field_name: str,
    mapping: FieldMapping,
    index: dict[str, int],
    row: list[str],
    blueprint: Blueprint,
) -> Decimal | None:
    opts = blueprint.read_options
    assert mapping.debit_column is not None and mapping.credit_column is not None
    total = Decimal(0)
    found = False
    for column, sign in ((mapping.debit_column, -1), (mapping.credit_column, 1)):
        raw = clean(mapping, _cell(index, row, column) if column in index else None)
        if raw is None or raw.strip() == "":
            continue
        found = True
        number = abs(parse_decimal(raw, opts.decimal_separator, opts.thousands_separator))
        total += sign * number
    if not found:
        if mapping.optional:
            return None
        raise FieldError("debit and credit are both empty")
    return -total if mapping.sign == "invert" else total


def _take(
    name: str, section: Section, rows: list[tuple[str, int, Any]]
) -> list[tuple[str, int, Any]]:
    if name != "balances" or section.take is None:
        return rows
    kept: dict[tuple[str, Any], tuple[str, int, Any]] = {}
    for item in rows:
        key, _, rec = item
        ident = (key, rec.as_of) if section.take == "last_row_per_day" else (key, None)
        kept.pop(ident, None)
        kept[ident] = item
    return list(kept.values())
