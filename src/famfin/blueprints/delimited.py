"""Delimited-file interpreter (CSV, TSV): applies a blueprint to a delimited export."""

from __future__ import annotations

from pathlib import Path

from famfin.blueprints.model import Blueprint
from famfin.ports import ParseResult


class DelimitedParser:
    """Parses delimited export files according to a blueprint."""

    def can_parse(self, blueprint: Blueprint) -> bool:
        """Return True for blueprints with kind='delimited'.

        Args:
            blueprint: Blueprint to check.
        """
        raise NotImplementedError

    def parse(self, path: Path, blueprint: Blueprint) -> ParseResult:
        """Parse *path* as a delimited file using *blueprint*.

        Args:
            path: Path to the delimited file.
            blueprint: Blueprint describing the format.

        Raises:
            ValueError: If the file fails validation rules.
        """
        raise NotImplementedError
