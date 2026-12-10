"""ParserRegistry: maps blueprint kinds to Parser implementations."""

from __future__ import annotations

from famfin.blueprints.model import Blueprint
from famfin.ports import Parser


class ParserRegistry:
    """Registry that selects the right Parser for a given blueprint.

    Args:
        parsers: Available Parser implementations.
    """

    def __init__(self, parsers: list[Parser]) -> None:
        """Initialise with a list of available parsers.

        Args:
            parsers: Parser instances to register.
        """
        self._parsers = list(parsers)

    def get(self, blueprint: Blueprint) -> Parser:
        """Return the parser that handles *blueprint*.

        Args:
            blueprint: Blueprint to find a parser for.

        Raises:
            KeyError: If no registered parser handles this blueprint's kind.
        """
        for parser in self._parsers:
            if parser.can_parse(blueprint):
                return parser
        raise KeyError(f"no parser for blueprint kind '{blueprint.kind}'")
