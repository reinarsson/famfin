from __future__ import annotations

import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# openpyxl ships no type information and no stubs package is approved.
import openpyxl  # type: ignore[import-untyped]

from famfin.blueprints.model import (
    DATE_FIELDS,
    DECIMAL_FIELDS,
    LAYOUT_KEY_VALUE,
    Blueprint,
    Condition,
    FieldMapping,
    Read,
    RecordType,
    Section,
)
from famfin.blueprints.records import (
    AccountKeys,
    FieldError,
    asset_class_warning,
    build,
    build_rate,
    clean,
    convert,
)
from famfin.blueprints.validation import validate_result
from famfin.ports import ParseResult

MAX_XLSX_BYTES = 20 * 1024 * 1024
# Guards against a small archive that inflates hugely; see docs/SPEC.md S6.
MAX_XLSX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024

Row = tuple[Any, ...]
Workbook = Any  # openpyxl.Workbook, untyped
CellLookup = Callable[[FieldMapping], Any]


class WorkbookRefused(ValueError):
    """The file is too large or not a readable workbook; the message names no content."""


def _check_size(path: Path) -> None:
    try:
        size = path.stat().st_size
    except OSError:
        raise WorkbookRefused("file cannot be read") from None
    if size > MAX_XLSX_BYTES:
        raise WorkbookRefused(
            f"file is larger than the {MAX_XLSX_BYTES // (1024 * 1024)} MiB limit"
        )
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(info.file_size for info in archive.infolist()) > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise WorkbookRefused("file expands beyond the allowed size")
    except zipfile.BadZipFile:
        raise WorkbookRefused("file is not a readable xlsx workbook") from None
    except OSError:
        raise WorkbookRefused("file cannot be read") from None


@contextmanager
def open_workbook(path: Path) -> Iterator[Workbook]:
    """Open read-only with cached values; openpyxl parses its XML with defusedxml (S6)."""
    if openpyxl.DEFUSEDXML is not True:  # OPENPYXL_DEFUSEDXML=False turns the protection off (S6)
        raise WorkbookRefused("xlsx reading requires defusedxml")
    _check_size(path)
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:  # openpyxl raises many types for corrupt files; none is worth echoing
        raise WorkbookRefused("file is not a readable xlsx workbook") from None
    try:
        yield workbook
    finally:
        workbook.close()


def _text(cell: Any) -> str:
    return cell.strip() if isinstance(cell, str) else ""


def _blank(cell: Any) -> bool:
    return cell is None or (isinstance(cell, str) and cell.strip() == "")


class LabelNotFound(ValueError):
    """A mapped label is absent from its sheet; optional mappings tolerate this."""


class _Sheets:
    """Row cache and label index for the sheets of one open workbook."""

    def __init__(self, workbook: Workbook, label: str) -> None:
        self._workbook = workbook
        self._label = label
        self._rows: dict[str, list[Row]] = {}
        self._labels: dict[str, dict[str, list[Any]]] = {}

    def rows(self, sheet: str) -> list[Row]:
        if sheet not in self._rows:
            if sheet not in self._workbook.sheetnames:
                raise ValueError(f"{self._label}: sheet {sheet!r} not found in the workbook")
            try:
                worksheet = self._workbook[sheet]
                worksheet.reset_dimensions()  # stored dimensions may be stale or wrong
                self._rows[sheet] = list(worksheet.iter_rows(min_row=1, values_only=True))
            except Exception:  # parsing is lazy; a damaged sheet must not leak parser details
                raise WorkbookRefused("file is not a readable xlsx workbook") from None
        return self._rows[sheet]

    def labelled(self, sheet: str, label: str) -> Any:
        if sheet not in self._labels:
            index: dict[str, list[Any]] = {}
            for row in self.rows(sheet):
                name = _text(row[0]) if row else ""
                if name:
                    index.setdefault(name, []).append(
                        next((c for c in row[1:] if not _blank(c)), None)
                    )
            self._labels[sheet] = index
        found = self._labels[sheet].get(label, [])
        if not found:
            raise LabelNotFound(f"{self._label}: sheet {sheet!r}: label {label!r} not found")
        if len(found) > 1:
            raise ValueError(
                f"{self._label}: sheet {sheet!r}: label {label!r} occurs more than once"
            )
        return found[0]


def _quantize(value: float, decimals: int) -> Decimal:
    try:
        number = Decimal(repr(value))
        if not number.is_finite():
            raise FieldError("not a valid number")
        return number.quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_EVEN)
    except InvalidOperation:
        raise FieldError("not a valid number") from None


def _brackets(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("(") and stripped.endswith(")"):
        return "-" + stripped[1:-1].strip()
    return text


def _decimals(mapping: FieldMapping, opts: Read) -> int:
    return opts.decimals if mapping.decimals is None else mapping.decimals


def convert_cell(field_name: str, mapping: FieldMapping, cell: Any, opts: Read) -> Any:
    """Turn one cell into the typed value of a canonical field; messages never hold the cell."""
    if isinstance(cell, str) and cell.strip() in opts.null_values:
        cell = None
    if isinstance(cell, bool):
        raise FieldError("boolean cell is not valid")
    typed_decimal = field_name in DECIMAL_FIELDS
    if typed_decimal and isinstance(cell, int | float):
        number = (
            Decimal(cell) if isinstance(cell, int) else _quantize(cell, _decimals(mapping, opts))
        )
        return -number if mapping.sign == "invert" else number
    if field_name in DATE_FIELDS and isinstance(cell, datetime | date):
        return cell.date() if isinstance(cell, datetime) else cell
    if cell is not None and not isinstance(cell, str):
        return _convert_other(field_name, mapping, cell, opts)
    text = clean(mapping, None if _blank(cell) else cell)
    if typed_decimal and opts.negative_brackets and text is not None:
        text = _brackets(text)
    return convert(
        field_name,
        mapping,
        text,
        date_format=opts.date_format,
        decimal_separator=opts.decimal_separator,
        thousands_separator=opts.thousands_separator,
    )


def _convert_other(field_name: str, mapping: FieldMapping, cell: Any, opts: Read) -> Any:
    if isinstance(cell, int | float) and field_name not in DATE_FIELDS:
        # A number in a text field (an identifier typed as a number): keep digits, no float noise.
        text = _number_text(cell, _decimals(mapping, opts))
        return convert(field_name, mapping, clean(mapping, text))
    raise FieldError("cell type does not fit the field")


def _number_text(cell: int | float, decimals: int) -> str:
    if isinstance(cell, int):
        return str(cell)
    number = _quantize(cell, decimals)
    if number == number.to_integral_value():
        return str(int(number))
    return format(number.normalize(), "f")


def _skipped(cond: Condition | None, index: dict[str, int], row: Row) -> bool:
    if cond is None or cond.column is None:
        return False
    pos = index.get(cond.column)
    cell = row[pos] if pos is not None and pos < len(row) else None
    if cond.is_empty is not None:
        return _blank(cell) == cond.is_empty
    return _text(cell) == cond.equals


def _identifier(cell: Any, opts: Read) -> str:
    if isinstance(cell, bool) or cell is None:
        return ""
    if isinstance(cell, int | float):
        try:
            text = _number_text(cell, opts.decimals)
        except FieldError:
            return ""
    else:
        text = str(cell).strip()
    return "" if text in opts.null_values else text


class XlsxParser:
    def can_parse(self, blueprint: Blueprint) -> bool:
        return blueprint.kind == "xlsx"

    def parse(self, path: Path, blueprint: Blueprint) -> ParseResult:
        label = f"{blueprint.id}@{blueprint.version}"
        try:
            with open_workbook(path) as workbook:
                return self._parse(_Sheets(workbook, label), blueprint, label)
        except WorkbookRefused as exc:
            raise ValueError(f"{label}: {exc}") from None

    def _parse(self, sheets: _Sheets, blueprint: Blueprint, label: str) -> ParseResult:
        keys = AccountKeys(blueprint.account.alias)
        result = ParseResult()
        for name, section in blueprint.sections():
            getattr(result, name).extend(
                self._section(label, name, section, blueprint, sheets, keys, result.warnings)
            )
        result.period = self._period(label, blueprint, sheets)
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
        sheets: _Sheets,
        keys: AccountKeys,
        warnings: list[str],
    ) -> list[Any]:
        assert section.sheet is not None
        opts = blueprint.read_options
        key = ""
        if name != "rates":
            key = self._key(label, name, blueprint, sheets, keys)
        if section.layout == LAYOUT_KEY_VALUE:
            records = [
                (1, f"[{name}] sheet {section.sheet!r}", self._label_lookup(sheets, section.sheet))
            ]
        else:
            records = self._table_records(label, name, section, blueprint, sheets)
        out: list[Any] = []
        for number, where, lookup in records:
            try:
                values = {
                    field_name: convert_cell_for(field_name, mapping, lookup, sheets, opts)
                    for field_name, mapping in section.fields.items()
                }
                record = build_rate(values) if name == "rates" else build(name, values, key)
                if name == "positions":
                    warning = asset_class_warning(label, number, values)
                    if warning:
                        warnings.append(warning)
            except FieldError as exc:
                raise ValueError(f"{label}: {where}: {exc}") from None
            out.append(record)
        if section.take == "last_row":
            return out[-1:]
        return out

    @staticmethod
    def _key(
        label: str, name: str, blueprint: Blueprint, sheets: _Sheets, keys: AccountKeys
    ) -> str:
        account = blueprint.account
        if account.label is None:
            return keys.key_for("")
        assert account.sheet is not None
        ident = _identifier(sheets.labelled(account.sheet, account.label), blueprint.read_options)
        if not ident:
            raise ValueError(f"{label}: [{name}] field account: identifier is empty")
        return keys.key_for(ident)

    # Messages name the section and field only, never the dates; see docs/blueprints.md "[period]".
    @staticmethod
    def _period(label: str, blueprint: Blueprint, sheets: _Sheets) -> tuple[date, date] | None:
        section = blueprint.period
        if section is None:
            return None
        lookup = XlsxParser._label_lookup(sheets, section.sheet)
        opts = blueprint.read_options
        found: dict[str, date] = {}
        for field_name, mapping in section.fields.items():
            try:
                value = convert_cell_for(field_name, mapping, lookup, sheets, opts)
            except FieldError as exc:
                raise ValueError(f"{label}: [period]: {exc}") from None
            if value is None:
                raise ValueError(f"{label}: [period]: field {field_name}: value is not present")
            found[field_name] = value
        if found["start"] > found["end"]:
            raise ValueError(f"{label}: [period]: start is after end")
        return found["start"], found["end"]

    @staticmethod
    def _label_lookup(sheets: _Sheets, sheet: str | None) -> CellLookup:
        assert sheet is not None
        return lambda mapping: sheets.labelled(sheet, mapping.label or "")

    @staticmethod
    def _table_records(
        label: str, name: str, section: Section, blueprint: Blueprint, sheets: _Sheets
    ) -> list[tuple[int, str, CellLookup]]:
        assert section.sheet is not None
        rows = sheets.rows(section.sheet)
        wanted = set(section.header_contains)
        start = next(
            (
                i
                for i, row in enumerate(rows)
                if wanted <= {_text(cell) for cell in row if _text(cell)}
            ),
            None,
        )
        if start is None:
            raise ValueError(f"{label}: [{name}] sheet {section.sheet!r}: header row not found")
        index: dict[str, int] = {}
        seen = Counter(_text(cell) for cell in rows[start])
        for pos, cell in enumerate(rows[start]):
            index.setdefault(_text(cell), pos)
        mappings = list(section.fields.items())
        mapped = {m.column for m in section.fields.values() if m.column is not None}
        if section.skip_where is not None and section.skip_where.column is not None:
            mapped.add(section.skip_where.column)
        for header in sorted(mapped):
            if seen[header] > 1:
                raise ValueError(
                    f"{label}: [{name}] sheet {section.sheet!r}: header {header!r} occurs "
                    "more than once"
                )
        for field_name, mapping in mappings:
            if mapping.column is not None and mapping.column not in index and not mapping.optional:
                raise ValueError(
                    f"{label}: [{name}] sheet {section.sheet!r}: field {field_name}: "
                    f"column {mapping.column!r} not found in the header row"
                )
        if section.skip_where is not None and section.skip_where.column not in index:
            raise ValueError(
                f"{label}: [{name}] sheet {section.sheet!r}: skip condition: column not found"
            )
        records: list[tuple[int, str, CellLookup]] = []
        for offset, row in enumerate(rows[start + 1 :], start=start + 2):
            if all(_blank(cell) for cell in row):
                break
            if _skipped(section.skip_where, index, row):
                continue
            records.append(
                (offset, f"[{name}] sheet {section.sheet!r} row {offset}", _row_lookup(index, row))
            )
        return records


def _row_lookup(index: dict[str, int], row: Row) -> CellLookup:
    def lookup(mapping: FieldMapping) -> Any:
        pos = index.get(mapping.column or "")
        return row[pos] if pos is not None and pos < len(row) else None

    return lookup


def convert_cell_for(
    field_name: str, mapping: FieldMapping, lookup: CellLookup, sheets: _Sheets, opts: Read
) -> Any:
    """Resolve the mapped cell (own row, own label or another sheet's label) and convert it."""
    try:
        if mapping.source_kind == "value":
            return convert_cell(field_name, mapping, mapping.value, opts)
        try:
            if mapping.source_kind == "sheet_label":
                assert mapping.sheet is not None and mapping.label is not None
                cell = sheets.labelled(mapping.sheet, mapping.label)
            else:
                cell = lookup(mapping)
        except LabelNotFound:
            if not mapping.optional:
                raise
            cell = None
        if (
            mapping.label is not None
            and _blank(cell)
            and not mapping.optional
            and (mapping.default is None)
        ):
            where = mapping.sheet or "this sheet"
            raise ValueError(f"sheet {where!r}: label {mapping.label!r} has no value")
        return convert_cell(field_name, mapping, cell, opts)
    except FieldError as exc:
        raise FieldError(f"field {field_name}: {exc}") from None
