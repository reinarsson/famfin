# Fictional workbooks and a blueprint for a spreadsheet account statement, built in tests.
from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl

from famfin.blueprints.loader import BlueprintLoader
from famfin.blueprints.model import Blueprint

SENTINEL = "ZZ-SECRET-77"

STATEMENT_TOML = """
[blueprint]
id = "example-sheet-statement"
version = 1
kind = "xlsx"
source = "example-bank"
produces = ["transactions", "balances"]
description = "Example spreadsheet account statement"
status = "approved"

[detect]
filename_glob = "*.xlsx"
required_sheets = ["Summary", "Activity"]

[read]
null_values = ["-"]
thousands_separator = ","
negative_brackets = true
date_format = "%d/%m/%Y %H:%M:%S"

[account]
sheet = "Summary"
label = "Username"

[transactions]
sheet = "Activity"
layout = "table"
header_contains = ["Date", "Type", "Amount"]
skip_where = { column = "Type", equals = "Total" }

[transactions.fields]
booking_date = { column = "Date" }
amount       = { column = "Amount" }
currency     = { sheet = "Summary", label = "Currency" }
description  = { column = "Details", optional = true, strip = true }
reference    = { column = "Ref", optional = true }

[balances]
sheet = "Activity"
layout = "table"
header_contains = ["Date", "Balance"]
take = "last_row"

[balances.fields]
as_of    = { sheet = "Summary", label = "End Date" }
balance  = { column = "Balance" }
currency = { sheet = "Summary", label = "Currency" }

[validate]
min_rows = 1
"""

KEY_VALUE_TOML = """
[blueprint]
id = "example-sheet-summary"
version = 1
kind = "xlsx"
produces = ["balances"]

[detect]
required_sheets = ["Summary"]

[account]
alias = "main"

[balances]
sheet = "Summary"
layout = "key_value"

[balances.fields]
as_of    = { label = "End Date", date_format = "%d/%m/%Y %H:%M:%S" }
balance  = { label = "Ending Equity" }
currency = { label = "Currency" }
"""


def summary_rows(**overrides: Any) -> list[list[Any]]:
    values: dict[str, Any] = {
        "Username": "FAKE-0042",
        "Name": "Fictional Person",
        "Currency": "USD",
        "End Date": "10/12/2026 23:59:59",
        "Ending Equity": 1234.5,
    }
    values.update(overrides)
    rows: list[list[Any]] = [[label, value] for label, value in values.items()]
    rows.insert(2, ["Name", "Second Name"])
    return rows


ACTIVITY_HEADER = ["Date", "Type", "Details", "Amount", "Ref", "Balance"]


def activity_rows() -> list[list[Any]]:
    return [
        ACTIVITY_HEADER,
        ["01/12/2026 10:00:00", "Deposit", " Top up ", 100, "-", 100],
        ["02/12/2026 11:30:00", "Fee", "Monthly", -0.5, "R2", 99.5],
        ["03/12/2026 12:00:00", "Total", "ignored", 0, "-", 99.5],
        [None, None, None, None, None, None],
        ["99/99/9999", "After gap", "never read", "bad", None, "bad"],
    ]


def make_workbook(path: Path, sheets: dict[str, list[list[Any]]]) -> Path:
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    workbook.save(path)
    return path


def statement(path: Path, summary: list[list[Any]] | None = None, activity: Any = None) -> Path:
    return make_workbook(
        path,
        {
            "Summary": summary if summary is not None else summary_rows(),
            "Activity": activity if activity is not None else activity_rows(),
        },
    )


def load(directory: Path, name: str, toml: str) -> Blueprint:
    directory.mkdir(exist_ok=True)
    (directory / f"{name}@1.toml").write_text(toml, encoding="utf-8")
    return BlueprintLoader([directory], include_builtin=False).newest(name)
