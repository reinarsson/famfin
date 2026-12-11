# Blueprints

A blueprint tells famfin how to read one export format, in one version. It is data, not code:
famfin has one interpreter per file kind (`delimited`, `xml`, `xlsx`) that applies any blueprint. When an
institution changes its export, you add a new blueprint version; no code changes.

Blueprints for standard formats can ship with famfin. Blueprints for an institution's own format
live in `private/blueprints/`, which is gitignored and versioned in the local `private/` git
repository. The examples below are fictional.

## Files and versions

- File name: `<format-id>@<version>.toml`, for example `bank-a-csv@2.toml`.
- `format-id` is lowercase with hyphens; `version` is an integer starting at 1.
- An approved version is never edited. A changed export gets the next version; earlier versions
  stay, so archived files still re-import exactly as before.
- Each version has fixtures in `private/fixtures/<format-id>/<version>/`: `sample.<ext>` (sanitized)
  and `expected.json` (the approved canonical output).
- Detection tries the newest version first and records the version used on the ImportBatch.

## Sections

| Section | Purpose |
|---|---|
| `[blueprint]` | Identity: `id`, `version`, `kind`, `source` (source id, omitted for standard formats), `produces`, `description`, `status` (`draft` or `approved`) |
| `[detect]` | How to recognise the file: `filename_glob`, `encoding`, and for delimited files `header_contains`; for XML `root_element` and optional `required_paths`; for xlsx `required_sheets` |
| `[read]` | Delimited: `delimiter`, `quotechar`, `header_row`, `skip_rows_after_header`, `skip_footer_rows`, `decimal_separator`, `thousands_separator`, `date_format`, `skip_rows_where`. xlsx: `null_values`, `negative_brackets`, `decimals`, `decimal_separator`, `thousands_separator`, `date_format` (see "xlsx workbooks") |
| `[account]` | How to find the account: `column` / `attribute` holding an identifier (matched by suffix against `match` in config), or a fixed `alias` when an export is always one account; for xlsx `sheet` + `label` (a labelled cell) |
| `[transactions]`, `[balances]`, `[positions]`, `[rates]`, `[valuations]` | One section per record type the format `produces`. Each has a `fields` table mapping canonical fields to the file. XML sections also have `container` (repeating parent, for example one per account), `records` (path below the container) and `container_fields` (values taken from the container). Optional: `skip_where` (for example `{ attribute = "currency", equals = "TOTAL" }`), and for balances in delimited files and xlsx tables `take` (`last_row_per_day`, `last_row`; xlsx only `last_row`) |
| `[period]` | Optional, xlsx only: the first and last day the export covers (`start`, `end`); see "Export period" |
| `[validate]` | Checks that make silent misreads loud: `min_rows` (counts transactions, balances, positions and valuations; rates are auxiliary and do not count unless the format produces only rates), `required_fields`, `balance_continuity`, `currencies` |

### Field mappings

Each canonical field maps to exactly one of:

| Mapping | Meaning |
|---|---|
| `{ column = "Name" }` | Delimited: value of that column |
| `{ attribute = "name" }` | XML: attribute of the record element |
| `{ path = "Child/Text" }` | XML: text of a child element, relative to the record |
| `{ value = "CHF" }` | A constant |
| `{ debit_column = "A", credit_column = "B" }` | Amount split over two columns; debit becomes negative |
| `{ column = "Amount", sign = "invert" }` | Signed amount with the opposite sign convention |

A debit/credit pair yields `credit - debit`, using the absolute value of each cell, so a debit
is always negative; an empty cell counts as zero, and both empty is an error unless `optional`.
`sign = "invert"` is applied afterwards. Numbers are read with the `[read]` separators (XML:
plain `.` decimals).

Optional keys on any mapping: `optional = true`, `date_format`, `strip`, `default`,
`replace = { "from" = "to" }`.

Canonical fields per record type (see `docs/SPEC.md`, canonical model):
- transactions: `booking_date`, `value_date`, `amount`, `currency`, `original_amount`,
  `original_currency`, `description`, `counterparty`, `reference`
- balances: `as_of`, `balance`, `currency`
- positions: `as_of`, `symbol`, `isin`, `asset_class`, `currency`, `quantity`, `price`,
  `market_value`, `cost_basis`
- rates: `as_of`, `from_currency`, `to_currency`, `rate` (1 unit of `from_currency` = `rate`
  units of `to_currency`; a source quoted the other way must swap the from/to mappings)
- valuations: `as_of`, `total_value`, `currency`, `cost` (`total_value` and `cost` share the one
  `currency`)

Required canonical fields per record type (a mapping may use `optional = true`, but the field
must be mapped, in `fields` or, for XML, `container_fields`):
- transactions: `booking_date`, `amount`, `currency` (`value_date` defaults to `booking_date`;
  `original_amount` needs `original_currency`)
- balances: `as_of`, `balance`, `currency`
- positions: `as_of`, `symbol`, `currency`, `quantity`, `price`, `market_value`
- rates: `as_of`, `from_currency`, `to_currency`, `rate` (all required; `rate` must be greater
  than 0; currencies are 3 letters, are uppercased and must differ)
- valuations: `as_of`, `total_value`, `currency` (`cost` is optional)

A `valuations` record is one total for the whole account on a date, for a source that reports no
per-instrument positions (it may include cash). It is a record of the account, so the section
needs an `[account]` like balances do. Two valuations with the same account and date in one file
fail the file; the reason names the record type and date, never amounts. How reports use
valuations is in `docs/SPEC.md`, "Views".

Rates are not tied to an account. A `[rates]` section has the same structure as the others, but
for XML its `container` and `records` are required and the container need not equal the
`[account]` container. Within a file, identical duplicate rates collapse and two different rates
for the same (`as_of`, `from_currency`, `to_currency`) fail the file; the reason names the pair
and date, never the rate.

An unknown or empty `asset_class` becomes `OTHER` and adds a warning (no value is echoed).

### XML containers and paths

Each XML section names a `container` and `records`. With an attribute account, every section's
`container` must equal `[account] container`, except `[rates]`. Paths (`required_paths`,
`container`, `records`, `path`) use a simple subset: tag names separated by `/`, no predicates,
wildcards or prefixes; containers and `required_paths` are relative to the root element,
`records` and `path` to their container or record. DTDs are forbidden.

### Conditions and `take`

`skip_where` and `skip_rows_where` take a single condition: one of `column`, `attribute`,
`path`, and one of `equals` or `is_empty`. `skip_rows_where` needs `column`. In xlsx tables `skip_where` uses `column` (the header text). Trailing empty rows
are dropped before `skip_footer_rows` applies.

`take` (balances in delimited files and xlsx tables) assumes chronological file order, oldest
first: `last_row_per_day` (delimited only) keeps the last row of each account and day, `last_row`
the last row of each account.
`balance_continuity = true` requires `take` on `[balances]` (and both transactions and balances).

### xlsx workbooks

Kind `xlsx` reads the cached cell values of a workbook (formulas are never evaluated), read-only,
and refuses files above 20 MiB. A section names a `sheet` and a `layout`:

- `table`: `header_contains` lists header texts; the header row is the first row whose cells
  (compared stripped and exactly) include every entry. Records are the rows below it up to the
  first completely empty row. `{ column = "Amount" }` is the header text. `take = "last_row"`
  (balances) keeps only the last record. `skip_where` uses `column`.
- `key_value`: label in the first column, value in the first non-empty cell to its right. The
  section yields one record. `{ label = "Currency" }` reads that cell; a mapped label must occur
  exactly once in the first column.
- `{ sheet = "Summary", label = "End Date" }` reads a labelled cell of another sheet, in either
  layout (for example a statement date used as `as_of` of rows in a table). `[account]` takes the
  same `sheet` + `label` pair, or an `alias`.

Cells: a number cell becomes a `Decimal` (an integer exactly; a float through its shortest
text form, rounded half-even to `decimals`, default 6, so no binary noise); a boolean is an
error. Text cells equal to a `null_values` entry are empty for every field; text numbers use
`decimal_separator` (`.`) and `thousands_separator` (empty unless set, as for delimited files;
`"1,50"` without a configured separator fails instead of becoming 150), and with `negative_brackets = true`
`(12.50)` is `-12.50`. Date cells are used as dates (time dropped); text dates use the field's
`date_format`, else `[read] date_format`. Text fields take text cells and, for number cells,
their digits. `decimals` is 0 to 18. Float values with more digits than `decimals` are rounded, so mappings of
rates or fractional quantities should set a higher `decimals`, per field
(`rate = { column = "Rate", decimals = 8 }`, overriding `[read] decimals`). Detection opens the workbook read-only and checks `required_sheets`, which
is required and must list every sheet the blueprint uses (sections, account, `sheet` mappings). A
mapped header or label that occurs more than once is an error. `optional = true` on a label
mapping makes a missing label, or one with no value to its right, empty. The value of a label is
the next non-empty cell to its right in the same row, so a blank value cell makes the lookup take
the cell after it.
Errors name the sheet, row or label and field, never cell values.

```toml
[blueprint]
id = "example-sheet-statement"
version = 1
kind = "xlsx"
source = "example-bank"
produces = ["transactions", "balances"]

[detect]
filename_glob = "*.xlsx"
required_sheets = ["Summary", "Activity"]

[read]
null_values = ["-"]
thousands_separator = ","   # for text numbers like "1,234.50"
negative_brackets = true
date_format = "%d/%m/%Y %H:%M:%S"   # for text dates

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

[balances]
sheet = "Activity"
layout = "table"
header_contains = ["Date", "Balance"]
take = "last_row"

[balances.fields]
as_of    = { sheet = "Summary", label = "End Date" }
balance  = { column = "Balance" }
currency = { sheet = "Summary", label = "Currency" }
```

A summary-only workbook uses `layout = "key_value"` with `{ label = "Ending Equity" }` mappings.

### Export period

An optional `[period]` section records the first and last day the file covers. It is stored on the
import batch and shown in the batches list; it does not change what is imported. It is supported
for kind `xlsx` only: an xml or delimited blueprint that declares `[period]` is rejected when it
loads, with a message naming the section, until a source needs it there.

`[period]` is `key_value`-like: `sheet`, `layout = "key_value"` (the only layout) and a `fields`
table with exactly `start` and `end`, both dates. Each is mapped by `{ label = "..." }` (a labelled
cell of that sheet), `{ sheet = "...", label = "..." }` (a labelled cell of another sheet) or
`{ value = "..." }`; date parsing follows the same rules as other dates (date cells, or text with
`date_format`). A missing label or value fails the parse. A `start` after `end` fails the parse;
the message names the `[period]` section, never the dates.

Example (fictional): a broker without per-instrument positions exports one workbook with a
summary sheet (account, currency, period, total value, net deposits) and a cash sheet. The total
becomes a valuation, the last cash row a balance dated by the summary's end date, and the summary
dates the period.

```toml
[blueprint]
id = "example-sheet-valuation"
version = 1
kind = "xlsx"
source = "example-valuer"
produces = ["valuations", "balances"]

[detect]
filename_glob = "*.xlsx"
required_sheets = ["Summary", "Cash"]

[read]
date_format = "%d/%m/%Y"

[account]
sheet = "Summary"
label = "Account"

[valuations]
sheet = "Summary"
layout = "key_value"

[valuations.fields]
as_of       = { label = "End Date" }
total_value = { label = "Total Value" }
currency    = { label = "Currency" }
cost        = { label = "Net Deposits", optional = true }

[balances]
sheet = "Cash"
layout = "table"
header_contains = ["Date", "Balance"]
take = "last_row"

[balances.fields]
as_of    = { sheet = "Summary", label = "End Date" }
balance  = { column = "Balance" }
currency = { sheet = "Summary", label = "Currency" }

[period]
sheet = "Summary"
layout = "key_value"

[period.fields]
start = { label = "Start Date" }
end   = { label = "End Date" }
```

Canonical output of that file (accounts and warnings omitted):

```json
"balances": [{"account": "acct-1", "as_of": "2026-12-31", "balance": "200.25", "currency": "USD"}],
"valuations": [{"account": "acct-1", "as_of": "2026-12-31", "total_value": "1000.5", "currency": "USD", "cost": "900"}],
"period": {"start": "2026-12-01", "end": "2026-12-31"}
```

### Detection

Detection tries the newest version of each id first. If two different ids match, the file is
ambiguous and no blueprint is used; the reason names the ids but never the file name or content.

### Canonical output

`blueprints test` prints, and `expected.json` stores, one JSON document: `accounts`
(`{key, identifier}` with the identifier masked as `****` plus its last 3 characters, or
`{key, alias}`), `transactions`, `balances`, `positions` (fields as listed above, plus
`account` = the per-file key such as `acct-1`), `rates` (only when non-empty), `valuations` (only when non-empty; `account`, `as_of`,
`total_value`, `currency`, `cost`), `period` (only when the blueprint declares one: `start`,
`end`) and `warnings`.
`rates` rows have `as_of`, `from_currency`, `to_currency` and `rate` (no `account`). The optional
keys are absent otherwise, so outputs and approved `expected.json` of blueprints without rates,
valuations or a period are unchanged. Numbers are strings,
dates ISO 8601, rows sorted, missing optional values `null`. Raw identifiers never appear.

## Example: delimited export (fictional bank)

A semicolon-separated export, Latin-1, Swiss number format, debit and credit in separate columns,
with a running balance.

```toml
[blueprint]
id = "example-bank-csv"
version = 1
kind = "delimited"
source = "example-bank"
produces = ["transactions", "balances"]
description = "Example Bank account statement export, CSV"
status = "approved"

[detect]
filename_glob = "*.csv"
encoding = "latin-1"
header_contains = ["Date", "Text", "Debit", "Credit", "Balance"]

[read]
delimiter = ";"
quotechar = '"'
header_row = 1
decimal_separator = "."
thousands_separator = "'"
date_format = "%d.%m.%Y"
skip_rows_where = { column = "Date", is_empty = true }

[account]
column = "Account"

[transactions.fields]
booking_date = { column = "Date" }
value_date   = { column = "Value date", optional = true }
amount       = { debit_column = "Debit", credit_column = "Credit" }
currency     = { value = "CHF" }
description  = { column = "Text", strip = true }
reference    = { column = "Reference", optional = true }

[balances]
take = "last_row_per_day"

[balances.fields]
as_of    = { column = "Date" }
balance  = { column = "Balance" }
currency = { value = "CHF" }

[validate]
min_rows = 1
required_fields = ["booking_date", "amount", "description"]
balance_continuity = true
```

## Example: XML report (fictional broker)

One statement element per account; positions are child records with attributes.

```toml
[blueprint]
id = "example-broker-xml"
version = 1
kind = "xml"
source = "example-broker"
produces = ["positions", "balances"]
description = "Example Broker daily activity report, XML"
status = "approved"

[detect]
filename_glob = "*.xml"
encoding = "utf-8"
root_element = "Report"
required_paths = ["Statements/Statement"]

[account]
container = "Statements/Statement"
attribute = "account"

[positions]
container = "Statements/Statement"
records = "Positions/Position"

[positions.container_fields]
as_of = { attribute = "date", date_format = "%Y%m%d" }

[positions.fields]
symbol       = { attribute = "symbol" }
isin         = { attribute = "isin", optional = true }
asset_class  = { attribute = "category" }
currency     = { attribute = "currency" }
quantity     = { attribute = "quantity" }
price        = { attribute = "price" }
market_value = { attribute = "value" }
cost_basis   = { attribute = "cost", optional = true }

[balances]
container = "Statements/Statement"
records = "Cash/CashLine"

[balances.container_fields]
as_of = { attribute = "date", date_format = "%Y%m%d" }

[balances.fields]
currency = { attribute = "currency" }
balance  = { attribute = "amount" }

[validate]
min_rows = 1
required_fields = ["symbol", "quantity", "market_value"]
```

## Example: rates section (fictional broker)

Added to the XML example above: `produces` gains `"rates"`, and the exchange-rate table of each
statement becomes rates. The container is the statement, as for the other sections, but could be
any repeating element. The sample XML:

```xml
<Statement account="ACC-0001234" date="20250131">
  <Rates>
    <Rate date="20250131" from="EUR" to="CHF" rate="0.9412"/>
  </Rates>
</Statement>
```

The blueprint, with 1 EUR = 0.9412 CHF:

```toml
[rates]
container = "Statements/Statement"
records = "Rates/Rate"

[rates.fields]
as_of         = { attribute = "date", date_format = "%Y%m%d" }
from_currency = { attribute = "from" }
to_currency   = { attribute = "to" }
rate          = { attribute = "rate" }
```

Canonical output (only present because the file has rates):

```json
"rates": [
  { "as_of": "2025-01-31", "from_currency": "EUR", "to_currency": "CHF", "rate": "0.9412" }
]
```

## Working with an agent

1. Put a sanitized sample in `private/fixtures/<format-id>/<version>/`. Keep structure, encoding,
   separators and quirks; replace names, identifiers and amounts. Never give an agent a real export.
2. Ask the agent to draft `private/blueprints/<format-id>@<version>.toml` from the sample and the
   source descriptor in `private/docs/sources/`, with `status = "draft"`.
3. `famfin blueprints validate` checks it against the schema. `famfin blueprints test <id>` prints
   the parsed canonical rows from the sample.
4. In your own terminal, run `famfin blueprints test <id> --file <real export>` and compare totals
   and a few rows with what the institution shows. Do not paste that output into a chat.
5. `famfin blueprints approve <id>` sets `status = "approved"` and writes `expected.json` from the
   sample. Commit both in the `private/` repository.
6. When an export changes, repeat with the next version number.
