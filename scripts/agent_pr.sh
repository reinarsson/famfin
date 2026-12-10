#!/usr/bin/env bash
# Push the current branch and open (or update) a PR as the GitHub App, never as the maintainer.
# Usage: bash scripts/agent_pr.sh <base-branch> <title> <body-file>
set -euo pipefail
base="${1:?base branch required}"
title="${2:?title required}"
body_file="${3:?body file required}"
branch="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$branch" == "main" ]]; then echo "Refusing to push main." >&2; exit 1; fi
if [[ -n "$(git ls-files private)" ]]; then echo "Refusing: files under private/ are tracked." >&2; exit 1; fi
: "${GH_APP_ID:?}" "${GH_APP_INSTALLATION_ID:?}" "${GH_APP_PRIVATE_KEY_PATH:?}"
if command -v uv >/dev/null 2>&1; then
  GH_APP_TOKEN="$(uv run python "$(dirname "${BASH_SOURCE[0]}")/gh_app_token.py")"
else
  GH_APP_TOKEN="$(python "$(dirname "${BASH_SOURCE[0]}")/gh_app_token.py")"
fi
export GH_APP_TOKEN
git -c credential.helper= -c 'credential.helper=!f() { echo username=x-access-token; echo "password=$GH_APP_TOKEN"; }; f' push -u origin "$branch"
if GH_TOKEN="$GH_APP_TOKEN" gh pr view "$branch" >/dev/null 2>&1; then
  echo "PR exists; pushed new commits."
else
  GH_TOKEN="$GH_APP_TOKEN" gh pr create --base "$base" --head "$branch" --title "$title" --body-file "$body_file"
fi
