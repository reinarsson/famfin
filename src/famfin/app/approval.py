from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path

from famfin.app.registry import ParserRegistry
from famfin.blueprints.canonical import to_json
from famfin.blueprints.model import Blueprint

_STATUS_LINE = re.compile(r'^(status\s*=\s*)"draft"', re.MULTILINE)


# The message is a safe one-line reason without values. See docs/SPEC.md "Import flow" (approve).
class ApprovalError(ValueError): ...


class ApprovalService:
    def __init__(self, registry: ParserRegistry) -> None:
        self._registry = registry

    def approve(self, blueprint: Blueprint, toml_path: Path, sample: Path) -> Path:
        ref = f"{blueprint.id}@{blueprint.version}"
        if blueprint.status == "approved":
            raise ApprovalError(f"{ref} is already approved")
        expected = sample.parent / "expected.json"
        if expected.exists():
            raise ApprovalError("expected.json already exists next to the sample; refusing")
        try:
            text = toml_path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            raise ApprovalError(f"{toml_path.name} cannot be read") from None
        new_text, changed = _STATUS_LINE.subn(r'\1"approved"', text, count=1)
        if not changed:
            raise ApprovalError(f'{toml_path.name}: no `status = "draft"` line to change')
        try:
            result = self._registry.get(blueprint).parse(sample, blueprint)
        except KeyError as exc:
            raise ApprovalError(str(exc.args[0])) from None
        except ValueError as exc:
            raise ApprovalError(str(exc)) from None
        expected_tmp = expected.with_name(expected.name + ".tmp")
        toml_tmp = toml_path.with_name(toml_path.name + ".tmp")
        try:
            expected_tmp.write_text(to_json(result), encoding="utf-8", newline="\n")
            toml_tmp.write_bytes(new_text.encode("utf-8"))
            os.replace(expected_tmp, expected)
            try:
                os.replace(toml_tmp, toml_path)
            except OSError:
                with contextlib.suppress(OSError):
                    expected.unlink()
                raise
        except OSError:
            raise ApprovalError(
                "could not write the approval files; nothing was approved"
            ) from None
        finally:
            for tmp in (expected_tmp, toml_tmp):
                with contextlib.suppress(OSError):
                    tmp.unlink(missing_ok=True)
        return expected
