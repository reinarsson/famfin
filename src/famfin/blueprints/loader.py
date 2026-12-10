"""Blueprint TOML loader: discovers and loads blueprints from configured directories."""

from __future__ import annotations

import csv
import io
import re
import tomllib
from collections import defaultdict
from fnmatch import fnmatchcase
from pathlib import Path

from pydantic import ValidationError

from famfin.blueprints.model import Blueprint
from famfin.blueprints.xml import parse_xml_text

BUILTIN_DIR = Path(__file__).parent / "builtin"
_NAME = re.compile(r"^(?P<id>[a-z0-9]+(?:-[a-z0-9]+)*)@(?P<version>[1-9][0-9]*)\.toml$")


class BlueprintLoadError(ValueError):
    """One or more blueprint files are invalid; ``errors`` holds one line per problem."""

    def __init__(self, errors: list[str]) -> None:
        """Create the error from message lines (each already ``<file>: ...``)."""
        super().__init__("\n".join(errors))
        self.errors = errors


def format_validation_error(file_name: str, exc: ValidationError) -> list[str]:
    """Format a pydantic error as ``<file>: [section] field: message`` lines.

    Only the location and message are used, never the input value.
    """
    lines: list[str] = []
    for err in exc.errors(include_input=False, include_url=False, include_context=False):
        loc = [str(part) for part in err["loc"]]
        msg = err["msg"].removeprefix("Value error, ")
        if not loc:
            lines.extend(f"{file_name}: {part}" for part in msg.split("\n"))
        else:
            where = ".".join(loc[1:]) or "(section)"
            lines.append(f"{file_name}: [{loc[0]}] {where}: {msg}")
    return lines


def load_blueprint_file(path: Path) -> tuple[Blueprint | None, list[str]]:
    """Load and validate one blueprint file.

    Args:
        path: ``<id>@<version>.toml``.

    Returns:
        ``(blueprint, [])`` on success, otherwise ``(None, error lines)``.
    """
    name = path.name
    match = _NAME.match(name)
    if match is None:
        return None, [f"{name}: file name must be <id>@<version>.toml (lowercase-hyphen id)"]
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        return None, [f"{name}: TOML syntax error: {exc}"]
    except UnicodeDecodeError:
        return None, [f"{name}: file is not valid UTF-8"]
    try:
        blueprint = Blueprint.model_validate(data)
    except ValidationError as exc:
        return None, format_validation_error(name, exc)
    if blueprint.id != match["id"] or blueprint.version != int(match["version"]):
        return None, [f"{name}: [blueprint] id/version: must match the file name"]
    return blueprint, []


class BlueprintLoader:
    """Loads Blueprint objects from TOML files in configured directories."""

    def __init__(
        self, dirs: list[Path], *, include_builtin: bool = True, strict: bool = True
    ) -> None:
        """Initialise the loader with a list of directories to search.

        Args:
            dirs: Directories to scan for ``<id>@<version>.toml`` files; missing ones are skipped.
            include_builtin: Also scan the built-in blueprint directory.
            strict: Raise BlueprintLoadError when any file is invalid. When False, invalid files
                are skipped and listed in ``errors``.

        Raises:
            BlueprintLoadError: In strict mode, if a file is invalid or an (id, version) repeats.
        """
        self.errors: list[str] = []
        self._blueprints: dict[tuple[str, int], Blueprint] = {}
        self._paths: dict[tuple[str, int], Path] = {}
        seen: set[Path] = set()
        scan = ([BUILTIN_DIR] if include_builtin else []) + list(dirs)
        for directory in scan:
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.toml")):
                resolved = path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                self._add(path)
        if strict and self.errors:
            raise BlueprintLoadError(self.errors)

    def _add(self, path: Path) -> None:
        blueprint, errors = load_blueprint_file(path)
        if blueprint is None:
            self.errors.extend(errors)
            return
        key = (blueprint.id, blueprint.version)
        if key in self._blueprints:
            self.errors.append(
                f"{path.name}: [blueprint] id/version: duplicate of {self._paths[key].name}"
                " in another directory or file"
            )
            return
        self._blueprints[key] = blueprint
        self._paths[key] = path

    def list_blueprints(self) -> list[tuple[str, int]]:
        """Return (blueprint_id, version) pairs for all discovered blueprints, sorted."""
        return sorted(self._blueprints)

    def load(self, blueprint_id: str, version: int) -> Blueprint:
        """Load a specific blueprint by id and version.

        Args:
            blueprint_id: The format id.
            version: The blueprint version.

        Raises:
            KeyError: If the blueprint is not found.
        """
        try:
            return self._blueprints[(blueprint_id, version)]
        except KeyError:
            raise KeyError(f"blueprint {blueprint_id}@{version} not found") from None

    def path_of(self, blueprint_id: str, version: int) -> Path:
        """Return the file a blueprint was loaded from.

        Raises:
            KeyError: If the blueprint is not found.
        """
        self.load(blueprint_id, version)
        return self._paths[(blueprint_id, version)]

    def newest(self, blueprint_id: str) -> Blueprint:
        """Return the highest version of *blueprint_id*.

        Raises:
            KeyError: If no version of the id exists.
        """
        versions = [v for (i, v) in self._blueprints if i == blueprint_id]
        if not versions:
            raise KeyError(f"blueprint {blueprint_id} not found")
        return self._blueprints[(blueprint_id, max(versions))]

    def detect(self, path: Path) -> Blueprint | None:
        """Return the newest matching blueprint for *path*, or None.

        Args:
            path: File to match against blueprint detection rules.
        """
        return self.detect_with_reason(path)[0]

    def detect_with_reason(self, path: Path) -> tuple[Blueprint | None, str]:
        """Detect the blueprint for *path* and explain a failure.

        The newest version of each id is tried first; older versions only if the newer one does
        not match. If two different ids match the file, it is ambiguous and nothing is returned.

        Args:
            path: File to match against blueprint detection rules.

        Returns:
            ``(blueprint, "")`` on a match, otherwise ``(None, reason)``. Reasons never contain
            file content.
        """
        by_id: dict[str, list[Blueprint]] = defaultdict(list)
        for (bp_id, _), blueprint in self._blueprints.items():
            by_id[bp_id].append(blueprint)
        matched: list[Blueprint] = []
        why: list[str] = []
        for bp_id in sorted(by_id):
            newest_first = sorted(by_id[bp_id], key=lambda b: b.version, reverse=True)
            for blueprint in newest_first:
                reason = _mismatch(blueprint, path)
                if reason is None:
                    matched.append(blueprint)
                    break
                why.append(f"{bp_id}@{blueprint.version}: {reason}")
        if len(matched) == 1:
            return matched[0], ""
        if matched:
            ids = ", ".join(sorted(b.id for b in matched))
            return None, f"ambiguous: this file matches several blueprints ({ids})"
        if not why:
            return None, "no blueprints are available to match this file"
        return None, "no blueprint matches this file: " + "; ".join(why)


def _mismatch(blueprint: Blueprint, path: Path) -> str | None:
    """Return why *blueprint* does not match *path*, or None when it matches."""
    det = blueprint.detect
    if not fnmatchcase(path.name.lower(), det.filename_glob.lower()):
        return "file name does not match the glob"
    try:
        text = path.read_bytes().decode(det.encoding)
    except UnicodeDecodeError:
        return f"cannot decode as {det.encoding}"
    except OSError:
        return "file cannot be read"
    text = text.removeprefix("﻿")
    if blueprint.kind == "delimited":
        if not det.header_contains:
            return None
        opts = blueprint.read_options
        header: list[str] = []
        try:
            reader = csv.reader(
                io.StringIO(text, newline=""), delimiter=opts.delimiter, quotechar=opts.quotechar
            )
            for number, row in enumerate(reader, start=1):
                if number == opts.header_row:
                    header = [cell.strip() for cell in row]
                    break
        except (csv.Error, ValueError, TypeError):
            return "not a readable delimited file"
        if not all(wanted in header for wanted in det.header_contains):
            return "header lacks the expected columns"
        return None
    try:
        root = parse_xml_text(text)
    except ValueError:
        return "not readable as XML"
    if root.tag != det.root_element:
        return "root element differs"
    try:
        for required in det.required_paths:
            if root.find(required) is None:
                return "a required path is missing"
    except (SyntaxError, KeyError, ValueError, TypeError, IndexError):
        return "invalid element path in the blueprint"
    return None
