@~/.claude/templates/engineering-base.md
@~/.claude/templates/python-standards.md
@docs/SPEC.md
@private/docs/README.md

# CLAUDE.md: famfin

## What this repo is

Local-first household finance dashboard that imports manually downloaded exports with versioned
blueprints. No credentials, no network calls for data, no AI at runtime. docs/SPEC.md (imported
above) is the source of truth; behaviour changes update it in the same PR. Blueprint format:
docs/blueprints.md. Real sources: private/docs/ (imported index above; read descriptors as needed).

## Agent team

Delegation policy is in engineering-base.md. famfin specifics:
- Lead: Opus. coder: Sonnet, in its own git worktree (`isolation: worktree`). standards-checker: Haiku, reports only.
- Before each PR: standards-checker, then `/code-review main...<branch>`; the coder fixes every [CRITICAL] finding.
- Hooks: `pre-pr-checks.sh` blocks `scripts/agent_pr.sh` until ruff, mypy and pytest pass;
  `format.sh` runs ruff on edited Python files; `famfin-home-guard.sh` blocks famfin commands without
  a temporary FAMFIN_HOME.
- Agents push and open PRs only with `bash scripts/agent_pr.sh <base> <title> <body-file>`.

## Rules (non-negotiable)

1. Never read the famfin home or any real export. Run famfin only with `FAMFIN_HOME="$(mktemp -d)"`.
2. Never stage or commit anything under `private/`, and never commit inside `private/` (the owner's repo).
   You may read it, and edit `private/blueprints/` or `private/docs/` when a task says so.
3. Never write `expected.json`, never set a blueprint to approved, never invent data for a real
   format. If a sanitized sample is missing, STOP and say so.
4. Public code, tests, docs, commits and PRs stay generic: no institution names tied to the owner,
   no identifiers or amounts. Engine tests use fictional data built in the test or the fictional
   examples from docs/blueprints.md.
5. New third-party dependencies need the owner's approval.
6. Never push to main, never merge, never change rulesets.

## famfin specifics (on top of the imported house standards)

- Domain value objects are frozen dataclasses; money is `Decimal` plus ISO currency.
- Blueprints are pydantic models loaded from TOML; validation errors name the file, section and
  field, and never echo values from a real export.
- XML via `defusedxml` only. File reading honours the blueprint's encoding.
- Storage tests use real SQLite in a tmp dir; import tests use a tmp FAMFIN_HOME with inbox/archive.
- Golden tests for real formats read `private/fixtures/<id>/<n>/` and skip when absent (CI).

## Overrides of house standards

- Layout follows docs/SPEC.md "Layout" (domain, ports, blueprints, parsers, app, adapters, config,
  cli, web) instead of the house `domain/interfaces` and `infrastructure/` layout, because
  interpreters and blueprints are the centre of this design.
- No FastAPI, Dash, Docker or Kubernetes until v0.3; those house sections do not apply yet.

## Commands

- Install: `uv sync` (or `python -m venv .venv` and `pip install -e ".[dev]"`)
- Checks: `ruff check . && ruff format --check . && mypy src && pytest --cov=famfin`
- Pre-commit: `pre-commit run --all-files`
- Try the CLI: `FAMFIN_HOME="$(mktemp -d)" uv run famfin init`

## Pre-PR checklist (standards-checker verifies)

- ruff, mypy, pytest and coverage green; gitleaks clean; no path under private/ in the branch.
- Tests added or updated for every change; docstrings current.
- No real identifiers, no float money, no new unapproved dependency, no AI or network call in import.
- docs/SPEC.md or docs/blueprints.md updated if behaviour changed. Conventional Commits; branch
  `feat/`, `fix/`, `chore/` or `refactor/`.
