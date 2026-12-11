from __future__ import annotations

from famfin.blueprints.model import Blueprint
from famfin.ports import Parser


class ParserRegistry:
    def __init__(self, parsers: list[Parser]) -> None:
        self._parsers = list(parsers)

    def get(self, blueprint: Blueprint) -> Parser:
        for parser in self._parsers:
            if parser.can_parse(blueprint):
                return parser
        raise KeyError(f"no parser for blueprint kind '{blueprint.kind}'")
