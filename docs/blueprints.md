# Blueprints

A blueprint tells famfin how to read one export format, in one version. It is data, not code:
famfin has one interpreter per file kind (`delimited`, `xml`) that applies any blueprint. When an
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
| `[detect]` | How to recognise the file: `filename_glob`, `encoding`, and for delimited files `header_contains`; for XML `root_element` and optional `required_paths` |
| `[read]` | Delimited only: `delimiter`, `quotechar`, `header_row`, `skip_rows_after_header`, `skip_footer_rows`, `decimal_separator`, `thousands_separator`, `date_format`, `skip_rows_where` |
| `[account]` | How to find the account: `column` / `attribute` holding an identifier (matched by suffix against `match` in config), or a fixed `alias` when an export is always one account |
| `[transactions]`, `[balances]`, `[positions]`, `[rates]` | One section per record type the format `produces`. Each has a `fields` table mapping canonical fields to the file. XML sections also have `container` (repeating parent, for example one per account), `records` (path below the container) and `container_fields` (values taken from the container). Optional: `skip_where` (for example `{ attribute = "currency", equals = "BASE_SUMMARY" }`), and for balances in delimited files `take` (`last_row_per_day`, `last_row`) |
| `[validate]` | Checks that make silent misreads loud: `min_rows` (counts transactions, balances and positions; rates are auxiliary and do not count unless the format produces only rates), `required_fields`, `balance_continuity`, `currencies` |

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

Required canonical fields per record type (a mapping may use `optional = true`, but the field
must be mapped, in `fields` or, for XML, `container_fields`):
- transactions: `booking_date`, `amount`, `currency` (`value_date` defaults to `booking_date`;
  `original_amount` needs `original_currency`)
- balances: `as_of`, `balance`, `currency`
- positions: `as_of`, `symbol`, `currency`, `quantity`, `price`, `market_value`
- rates: `as_of`, `from_currency`, `to_currency`, `rate` (all required; `rate` must be greater
  than 0; currencies are 3 letters, are uppercased and must differ)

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
`path`, and one of `equals` or `is_empty`. `skip_rows_where` needs `column`. Trailing empty rows
are dropped before `skip_footer_rows` applies.

`take` (delimited balances) assumes chronological file order, oldest first: `last_row_per_day`
keeps the last row of each account and day, `last_row` the last row of each account.
`balance_continuity = true` requires `take` on `[balances]` (and both transactions and balances).

### Detection

Detection tries the newest version of each id first. If two different ids match, the file is
ambiguous and no blueprint is used; the reason names the ids but never the file name or content.

### Canonical output

`blueprints test` prints, and `expected.json` stores, one JSON document: `accounts`
(`{key, identifier}` with the identifier masked as `****` plus its last 3 characters, or
`{key, alias}`), `transactions`, `balances`, `positions` (fields as listed above, plus
`account` = the per-file key such as `acct-1`), `rates` (only when non-empty) and `warnings`.
`rates` rows have `as_of`, `from_currency`, `to_currency` and `rate` (no `account`), so outputs
and approved `expected.json` of blueprints without rates are unchanged. Numbers are strings,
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
attribute = "accountId"

[positions]
container = "Statements/Statement"
records = "Positions/Position"

[positions.container_fields]
as_of = { attribute = "toDate", date_format = "%Y%m%d" }

[positions.fields]
symbol       = { attribute = "symbol" }
isin         = { attribute = "isin", optional = true }
asset_class  = { attribute = "assetCategory" }
currency     = { attribute = "currency" }
quantity     = { attribute = "position" }
price        = { attribute = "markPrice" }
market_value = { attribute = "positionValue" }
cost_basis   = { attribute = "costBasisMoney", optional = true }

[balances]
container = "Statements/Statement"
records = "Cash/CashLine"

[balances.container_fields]
as_of = { attribute = "toDate", date_format = "%Y%m%d" }

[balances.fields]
currency = { attribute = "currency" }
balance  = { attribute = "endingCash" }

[validate]
min_rows = 1
required_fields = ["symbol", "quantity", "market_value"]
```

## Example: rates section (fictional broker)

Added to the XML example above: `produces` gains `"rates"`, and the exchange-rate table of each
statement becomes rates. The container is the statement, as for the other sections, but could be
any repeating element. The sample XML:

```xml
<Statement accountId="X1234567" toDate="20250131">
  <Rates>
    <Rate date="20250131" fromCurrency="EUR" toCurrency="CHF" rate="0.9412"/>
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
from_currency = { attribute = "fromCurrency" }
to_currency   = { attribute = "toCurrency" }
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
