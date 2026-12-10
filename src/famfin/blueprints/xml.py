"""XML interpreter: applies a blueprint to an XML export using defusedxml."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree as SafeET

from famfin.blueprints.model import Blueprint, Condition, FieldMapping
from famfin.blueprints.records import (
    AccountKeys,
    FieldError,
    asset_class_warning,
    build,
    clean,
    convert,
)
from famfin.blueprints.validation import validate_result
from famfin.ports import ParseResult


def parse_xml_text(text: str) -> Element:
    """Parse XML text safely (no DTDs or entities).

    Raises:
        ValueError: If the text is not well-formed or uses forbidden constructs.
    """
    try:
        root: Element = SafeET.fromstring(text.removeprefix("\ufeff"), forbid_dtd=True)
    except ParseError as exc:
        raise ValueError(f"not well-formed XML: {exc}") from None
    except ValueError as exc:  # defusedxml forbidden constructs derive from ValueError
        raise ValueError(f"forbidden XML construct: {type(exc).__name__}") from None
    return root


def _find(element: Element, path: str) -> Element | None:
    try:
        return element.find(path)
    except (SyntaxError, KeyError, ValueError, TypeError, IndexError):
        raise FieldError("invalid element path in the blueprint") from None


def _findall(element: Element, path: str) -> list[Element]:
    try:
        return element.findall(path)
    except (SyntaxError, KeyError, ValueError, TypeError, IndexError):
        raise ValueError("invalid element path in the blueprint") from None


def _lookup(element: Element, mapping: FieldMapping) -> str | None:
    if mapping.source_kind == "value":
        return mapping.value
    if mapping.source_kind == "attribute":
        assert mapping.attribute is not None
        return element.get(mapping.attribute)
    assert mapping.path is not None
    child = _find(element, mapping.path)
    return None if child is None else (child.text or "")


def _skipped(cond: Condition | None, element: Element) -> bool:
    if cond is None:
        return False
    if cond.attribute is not None:
        raw = element.get(cond.attribute)
    else:
        assert cond.path is not None
        child = _find(element, cond.path)
        raw = None if child is None else (child.text or "")
    if cond.is_empty is not None:
        return ((raw or "").strip() == "") == cond.is_empty
    return raw is not None and raw.strip() == cond.equals


class XmlParser:
    """Parses XML export files according to a blueprint."""

    def can_parse(self, blueprint: Blueprint) -> bool:
        """Return True for blueprints with kind='xml'.

        Args:
            blueprint: Blueprint to check.
        """
        return blueprint.kind == "xml"

    def parse(self, path: Path, blueprint: Blueprint) -> ParseResult:
        """Parse *path* as an XML file using *blueprint*.

        Args:
            path: Path to the XML file.
            blueprint: Blueprint describing the format.

        Raises:
            ValueError: If the file fails validation rules. Messages name the blueprint,
                section, record number and field, never a value.
        """
        label = f"{blueprint.id}@{blueprint.version}"
        try:
            text = path.read_bytes().decode(blueprint.detect.encoding)
        except UnicodeDecodeError:
            raise ValueError(
                f"{label}: file cannot be decoded as {blueprint.detect.encoding}"
            ) from None
        try:
            root = parse_xml_text(text)
        except ValueError as exc:
            raise ValueError(f"{label}: {exc}") from None
        if root.tag != blueprint.detect.root_element:
            raise ValueError(f"{label}: root element differs from the blueprint")
        keys = AccountKeys(blueprint.account.alias)
        result = ParseResult()
        for name, section in blueprint.sections():
            assert section.container is not None and section.records is not None
            number = 0
            try:
                containers = _findall(root, section.container)
            except ValueError as exc:
                raise ValueError(f"{label}: [{name}] container: {exc}") from None
            for container in containers:
                shared: dict[str, Any] | None = None
                try:
                    elements = _findall(container, section.records)
                except ValueError as exc:
                    raise ValueError(f"{label}: [{name}] records: {exc}") from None
                for element in elements:
                    number += 1
                    if _skipped(section.skip_where, element):
                        continue
                    try:
                        if shared is None:
                            shared = self._shared(section.container_fields, container)
                        key = self._key(blueprint, container, keys)
                        values = dict(shared)
                        for field_name, mapping in section.fields.items():
                            values[field_name] = self._value(field_name, mapping, element)
                        record = build(name, values, key)
                        getattr(result, name).append(record)
                        if name == "positions":
                            warning = asset_class_warning(label, number, values)
                            if warning:
                                result.warnings.append(warning)
                    except FieldError as exc:
                        raise ValueError(f"{label}: [{name}] record {number}: {exc}") from None
        result.account_identifiers = keys.identifiers()
        result.account_aliases = keys.aliases()
        validate_result(blueprint, result)
        return result

    def _shared(self, mappings: dict[str, FieldMapping], container: Element) -> dict[str, Any]:
        return {name: self._value(name, m, container) for name, m in mappings.items()}

    @staticmethod
    def _value(field_name: str, mapping: FieldMapping, element: Element) -> Any:
        try:
            return convert(field_name, mapping, clean(mapping, _lookup(element, mapping)))
        except FieldError as exc:
            raise FieldError(f"field {field_name}: {exc}") from None

    @staticmethod
    def _key(blueprint: Blueprint, container: Element, keys: AccountKeys) -> str:
        attribute = blueprint.account.attribute
        if attribute is None:
            return keys.key_for("")
        ident = (container.get(attribute) or "").strip()
        if not ident:
            raise FieldError("field account: identifier is missing or empty")
        return keys.key_for(ident)
