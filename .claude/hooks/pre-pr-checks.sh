#!/usr/bin/env bash
# PreToolUse hook (Bash): block scripts/agent_pr.sh until the repo checks pass.
set -uo pipefail
input="$(cat)"
read -r is_pr cwd < <(printf '%s' "$input" | python -c '
import json, sys
d = json.load(sys.stdin)
cmd = d.get("tool_input", {}).get("command", "")
print("yes" if "scripts/agent_pr.sh" in cmd else "no", d.get("cwd", "."))
')
[ "$is_pr" = "yes" ] || exit 0
cd "$cwd" || exit 0
if command -v uv >/dev/null 2>&1; then run="uv run"
elif [ -x .venv/Scripts/python ]; then run=".venv/Scripts/python -m"
elif [ -x .venv/bin/python ]; then run=".venv/bin/python -m"
else run="python -m"; fi
fail=0
for check in "ruff check ." "ruff format --check ." "mypy src" "pytest -q --cov=famfin"; do
  if ! out="$($run $check 2>&1)"; then
    echo "Pre-PR check failed: $check" >&2
    printf '%s\n' "$out" | tail -n 40 >&2
    fail=1
  fi
done
if git diff --name-only main...HEAD | grep -q '^private/'; then
  echo "Pre-PR check failed: the branch contains files under private/." >&2
  fail=1
fi
if [ "$fail" -ne 0 ]; then echo "Fix these before running scripts/agent_pr.sh." >&2; exit 2; fi
exit 0
