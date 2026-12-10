#!/usr/bin/env bash
# PostToolUse hook (Write|Edit|MultiEdit): format the edited Python file with ruff. Never blocks.
input="$(cat)"
file_path="$(printf '%s' "$input" | python -c 'import json, sys; print(json.load(sys.stdin).get("tool_input", {}).get("file_path", ""))')"
case "$file_path" in *.py) ;; *) exit 0 ;; esac
cd "$(dirname "$file_path")" || exit 0
if command -v uv >/dev/null 2>&1; then run="uv run"; else run="python -m"; fi
$run ruff format --quiet "$file_path" >/dev/null 2>&1 || true
$run ruff check --fix --quiet "$file_path" >/dev/null 2>&1 || true
exit 0
