# famfin

famfin is a local-first household finance ledger. You download export files from your banks, card
providers, payment accounts and brokers yourself. famfin reads them with versioned **blueprints**,
turns them into one standard model, and stores them in a local SQLite database.

- **No credentials.** famfin never logs in anywhere and makes no network calls for data.
- **Your data stays local.** Exports, the archive and the database live in a home folder on your
  machine, never in this repository.
- **Deterministic.** Importing is plain code applying a blueprint, with no AI at runtime. The same
  file always gives the same result.
- **Keep raw.** Every imported file is archived unchanged, so history can be re-imported when a
  blueprint improves.
- **Exact money.** Amounts are `Decimal` plus an ISO currency, never floats.

The full specification is [docs/SPEC.md](docs/SPEC.md). The blueprint format is
[docs/blueprints.md](docs/blueprints.md).

## Status

v0.1, the import engine, works today:

- Blueprints for delimited files (CSV, TSV), XML and xlsx workbooks, with detection, validation and versioning.
- Import of transactions, balances and positions, with deduplication of overlapping exports.
- An archive of every imported file.
- Command-line views of positions and import history.

Not built yet: the local web UI (v0.3), and categories, transfers and FX conversion (v0.4). See
the roadmap in [docs/SPEC.md](docs/SPEC.md#roadmap).

## Install

You need Python 3.12 or newer, linked against SQLite 3.35 or newer (current Python builds are),
and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/reinarsson/famfin.git
cd famfin
uv sync                 # creates .venv with famfin and the dev tools
uv run famfin --help
```

Without uv: `python -m venv .venv`, activate it, then `pip install -e .` (add `pytest`, `ruff`
and `mypy` for development).

## Quick start

### 1. Create your famfin home

```bash
uv run famfin init
```

The home is `FAMFIN_HOME` if that is set. Otherwise it is your platform's user data folder, for
example `%LOCALAPPDATA%\famfin` on Windows or `~/.local/share/famfin` on Linux. famfin refuses a
home inside a git working tree, so your data cannot end up in a repository by accident.

```
<home>/
  config/    famfin.toml, banks.toml, cards.toml, investments.toml, other.toml
  inbox/     drop downloaded exports here (or set `inbox = "<path>"` in famfin.toml)
  archive/   imported files, moved to archive/<source>/<year of the latest date in the file>/
  data/      famfin.db (SQLite)
```

`init` copies the example config without overwriting anything, and running it again is safe.

### 2. Describe your sources

Edit `config/famfin.toml`:

```toml
schema_version = 1
base_currency = "CHF"
blueprint_dirs = ["C:/path/to/your/blueprints"]   # relative paths resolve from config/

[household]
members = ["me", "partner"]
```

Then add one table per source to the matching category file. This example goes in
`investments.toml`:

```toml
[example-broker]
name = "Example Broker"
country = "US"
blueprints = ["example-broker-xml"]   # formats this source exports in

[[example-broker.accounts]]
alias = "Brokerage"
owner = "me"            # must be in household.members
currency = "USD"
match = "9012"          # the last digits of the account identifier, never the full number
```

An account shared by the household sets `owner = "joint"` and may add `share = 0.5` (the part counted in each member's view; default 0.5). Pages have a Household/member selector (`?member=<name>`). The Investments page has a tab per source (`?source=<id>`), gain colours and a pie chart of the holdings by value.

famfin links each account in an export to a configured account by matching the end of its
identifier against `match`. Exactly one account must match: no match, or a match with several
accounts, fails the file. Identifiers are only ever shown masked, for example `****012`.

### 3. Import

Download an export from the institution's website and put it in `<home>/inbox/`. Then run:

```bash
uv run famfin import
```

Each file is detected, parsed, validated, saved in one database transaction, and archived. You get
one line per file:

```
imported report.xml: balances=1, positions=1, transactions=0
```

A file that matches no blueprint or fails validation stays in the inbox, with a reason that names
what did not match. Reasons never show account identifiers or amounts; at most a date, symbol or
currency, to point at the problem row.

### 4. Look at the data

```bash
uv run famfin show positions                          # latest snapshot per account
uv run famfin show positions --date 2026-12-06        # latest snapshot on or before a date
uv run famfin show positions --account "Brokerage"
uv run famfin batches list                            # import history, newest first
```

## Commands

| Command | What it does |
|---|---|
| `famfin init` | Create the home and copy the example config (never overwrites). |
| `famfin import [<file>] [--blueprint id@n]` | Import every file in the inbox, or one file. `--blueprint` skips detection. Exits 1 if any file failed. |
| `famfin batches list` | List the imported files with blueprint, record counts and number of warnings. |
| `famfin show positions [--date YYYY-MM-DD] [--account alias]` | Show holdings: quantity, price, market value. |
| `famfin serve [--port N]` | Start the local dashboard (net worth, investments with source tabs and a pie chart, cash) on `http://127.0.0.1:N/`, default port 8000. Always bound to 127.0.0.1. |
| `famfin blueprints list [--dir D]` | List the available blueprints and their status. |
| `famfin blueprints validate [--dir D]` | Check every blueprint against the schema. Exits 1 on any error. |
| `famfin blueprints schema [-o file]` | Write the blueprint JSON Schema, for editor validation. |
| `famfin blueprints test <id or id@n> [--file F] [--fixtures R] [--dir D]` | Parse a file (by default the blueprint's sanitized sample) and print the canonical rows as JSON. |
| `famfin blueprints approve <id or id@n> [--fixtures R] [--dir D]` | Freeze a blueprint version: write `expected.json` from its sample and set `status = "approved"`. |

## How importing behaves

- **Same file twice.** A file is imported once per (file hash, blueprint, version). Importing it
  again reports "already imported" and leaves the file in the inbox for you to delete.
- **Overlapping exports.** Transactions are deduplicated by a fingerprint of account, date,
  amount, currency and normalized description. Rows already stored are skipped and counted.
  Genuine identical transactions on the same day within one file are all kept.
- **Snapshots.** Positions and balances are snapshots. A newer import for an account and date
  replaces that whole snapshot, so a position missing from the newer file is removed.
- **One file failing never stops the others.** If a file's data is saved but the file cannot be
  moved to the archive, it is reported as imported with a warning to move it yourself.
- **Privacy.** Stored and printed file names have long digit runs masked (`statement_****678.csv`).
  The archived copy keeps its original name, with `-1`, `-2` added if that name is already taken.

## Blueprints

A blueprint is a TOML file, `<format-id>@<version>.toml`, that says how to recognise one export
format and how its columns or XML attributes map to the standard model. It contains no code. When
an institution changes its export, you add the next version. Old versions stay, so archived files
still re-import exactly as before. [docs/blueprints.md](docs/blueprints.md) describes the format,
with two fictional examples.

Blueprints for an institution's own format belong in a private folder outside this repository
(this project uses a gitignored `private/`). Point `blueprint_dirs` at that folder.

### Adding a new export format

1. Download the export and run `famfin import`. It reports no match.
2. Make a **sanitized sample**: the same structure, encoding and quirks, with fictitious names,
   identifiers and amounts. Save it as `fixtures/<format-id>/<version>/sample.<ext>` next to your
   blueprints folder.
3. Write the blueprint as `<format-id>@<version>.toml` with `status = "draft"`. A coding assistant
   can draft it from the sanitized sample; never give one a real export.
4. Run `famfin blueprints validate`, then `famfin blueprints test <format-id>`.
5. In your own terminal, run `famfin blueprints test <format-id> --file <real export>` and compare
   the totals with what the institution shows.
6. Run `famfin blueprints approve <format-id>`. It writes `expected.json`, the golden output that
   regression tests compare against, and marks the version approved. Approved versions are never
   edited.

## Security

- famfin stores no credentials, makes no network calls, and runs no AI during import.
- The home, with its config, inbox, archive and database, must not be inside a git working tree.
  famfin refuses one that is. It also refuses a configured inbox inside a git working tree, or
  inside the famfin home other than `<home>/inbox`.
- Account identifiers are matched by suffix and only ever shown masked. Error messages never
  contain account identifiers or amounts from an export.
- XML is parsed with `defusedxml`, with DTDs forbidden; xlsx workbooks are read through `openpyxl`
  (read-only, size-limited; parsed through `defusedxml`, and reading is refused if that is
  disabled).
- Never commit real exports or the database. Only sanitized samples belong next to blueprints.

See [SECURITY.md](SECURITY.md) for reporting a vulnerability.

## Development

```bash
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest --cov=famfin
```

- **Layout** (`src/famfin/`, hexagonal):
  - `domain/` holds the canonical model.
  - `ports/` holds the Protocols.
  - `blueprints/` holds the model, loader and interpreters.
  - `app/` holds the import service, processors and reports.
  - `adapters/` holds the file store, SQLite on SQLAlchemy Core, and config-backed account
    resolution.
  - `config/` and `cli/` hold configuration loading and the commands.
- **Tests** are mostly integration tests: real SQLite in a temporary folder, a temporary
  `FAMFIN_HOME`, and fictional data only. The golden tests compare approved blueprints with their
  `expected.json`, and skip when no private fixtures are present, as in CI.
- **Run famfin by hand** only against a throwaway home: `FAMFIN_HOME="$(mktemp -d)" uv run famfin init`.
- **Contributing:** `docs/SPEC.md` is the source of truth, and behaviour changes update it in the
  same PR. Use Conventional Commits and `feat/`, `fix/`, `chore/` or `refactor/` branches. New
  dependencies need the maintainer's approval.

More detail is in [docs/architecture.md](docs/architecture.md) and [docs/sources.md](docs/sources.md).

## License

MIT. See [LICENSE](LICENSE).
