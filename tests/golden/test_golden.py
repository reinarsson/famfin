"""Golden tests: sanitized samples in private/fixtures parse to the approved expected.json.

Skipped when ``private/`` is absent (CI) or no blueprint has both a sample and an
``expected.json`` yet.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from famfin.app.registry import ParserRegistry
from famfin.blueprints.canonical import to_canonical
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import load_blueprint_file
from famfin.blueprints.xml import XmlParser

REGISTRY = ParserRegistry([DelimitedParser(), XmlParser()])
PRIVATE = Path(__file__).resolve().parents[2] / "private"


def _cases() -> list[Any]:
    cases: list[Any] = []
    for toml in sorted((PRIVATE / "blueprints").glob("*@*.toml")):
        bp_id, _, version = toml.stem.partition("@")
        folder = PRIVATE / "fixtures" / bp_id / version
        samples = sorted(folder.glob("sample.*"))
        expected = folder / "expected.json"
        if not samples or not expected.is_file():
            continue
        blueprint, _ = load_blueprint_file(toml)
        mark = ()
        if blueprint is None:
            mark = (pytest.mark.skip(reason="blueprint does not load"),)
        elif blueprint.status != "approved":
            mark = (pytest.mark.skip(reason="blueprint is still a draft; golden needs approval"),)
        cases.append(pytest.param(toml, samples[0], expected, id=toml.stem, marks=mark))
    return cases


_CASES = _cases()


@pytest.mark.skipif(
    not _CASES, reason="no private/ blueprint has a sample and an approved expected.json"
)
@pytest.mark.parametrize(("toml", "sample", "expected"), _CASES)
def test_sample_matches_expected(toml: Path, sample: Path, expected: Path) -> None:
    blueprint, errors = load_blueprint_file(toml)
    assert blueprint is not None, errors
    result = REGISTRY.get(blueprint).parse(sample, blueprint)
    assert to_canonical(result) == json.loads(expected.read_text(encoding="utf-8"))
