"""XML interpreter: applies a blueprint to an XML export using defusedxml."""

from __future__ import annotations

from pathlib import Path

from famfin.blueprints.model import Blueprint
from famfin.ports import ParseResult


class XmlParser:
    """Parses XML export files according to a blueprint."""

    def can_parse(self, blueprint: Blueprint) -> bool:
        """Return True for blueprints with kind='xml'.

        Args:
            blueprint: Blueprint to check.
        """
        raise NotImplementedError

    def parse(self, path: Path, blueprint: Blueprint) -> ParseResult:
        """Parse *path* as an XML file using *blueprint*.

        Args:
            path: Path to the XML file.
            blueprint: Blueprint describing the format.

        Raises:
            ValueError: If the file fails validation rules.
        """
        raise NotImplementedError
