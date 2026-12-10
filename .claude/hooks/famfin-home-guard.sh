#!/usr/bin/env bash
# PreToolUse hook (Bash): famfin CLI commands run by agents must use a temporary FAMFIN_HOME.
# Exit 2 blocks the tool call and shows stderr to Claude.
input="$(cat)"
cmd="$(printf '%s' "$input" | python -c 'import json, sys; print(json.load(sys.stdin).get("tool_input", {}).get("command", ""))')"
if ! printf '%s' "$cmd" | grep -Eq '(^|[;&|( ])famfin +(init|import|batches|show|blueprints|serve)( |$)|-m famfin( |$)'; then exit 0; fi
if printf '%s' "$cmd" | grep -q 'FAMFIN_HOME=' && ! printf '%s' "$cmd" | grep -qiE 'AppData[/\\]Local[/\\]famfin'; then exit 0; fi
echo "Run famfin with a temporary home: FAMFIN_HOME=\"\$(mktemp -d)\" famfin ... Never against the real famfin home." >&2
exit 2
