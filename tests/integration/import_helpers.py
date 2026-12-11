from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from typer.testing import CliRunner

from famfin.adapters.sqlite_repo import SqliteLedgerRepository
from famfin.cli.main import app

# Fictional data only; see docs/SPEC.md S3 and S5.
runner = CliRunner()

FAMFIN_TOML = """\
schema_version = 1
base_currency = "CHF"
blueprint_dirs = ["BDIR"]

[household]
members = ["ann"]
"""

BANKS_TOML = """\
[example-bank]
name = "Example Bank"
country = "CH"
blueprints = ["example-bank-csv"]

[[example-bank.accounts]]
alias = "Main"
owner = "ann"
currency = "CHF"
match = "0123"
"""

INVEST_TOML = """\
[example-broker]
name = "Example Broker"
country = "US"
blueprints = ["example-broker-xml"]

[[example-broker.accounts]]
alias = "Broker A"
owner = "ann"
currency = "USD"
match = "567"

[[example-broker.accounts]]
alias = "Broker B"
owner = "ann"
currency = "CHF"
match = "321"
"""

HEADER = "Date;Text;Debit;Credit;Balance;Reference;Value date;Account\n"


def run(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, list(args))
    return result.exit_code, result.output


def repo(home: Path) -> SqliteLedgerRepository:
    return SqliteLedgerRepository(home / "data" / "famfin.db")


def fingerprints(home: Path) -> set[str]:
    with closing(sqlite3.connect(home / "data" / "famfin.db")) as conn:
        return {r[0] for r in conn.execute("SELECT fingerprint FROM transactions")}
