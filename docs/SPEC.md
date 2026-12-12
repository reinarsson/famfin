# famfin specification

## Purpose
A local-first dashboard of household finances. The owner downloads export files from banks, card
providers, payment accounts, brokers and receipt stores; famfin imports them into one standard
model and shows them on a local web page. Code is public; financial data never leaves the owner's
machine, and famfin holds no credentials for any institution.

Related documents: `docs/architecture.md` (diagrams and class model), `docs/blueprints.md` (the
blueprint format), `docs/sources.md` (the source descriptor format). This file is the source of
truth; when they disagree, this file wins and the others are updated.

## Principles
- Hexagonal architecture: pure domain, ports as Protocols, adapters at the edge.
- Files in, standard model out. Every source is handled the same way: an export file is matched to
  a blueprint or a standard-format parser, parsed into the canonical model, and stored.
- Declarative where possible: the structure of a source's export lives in a versioned blueprint,
  not in code. Code exists for file kinds (delimited text, XML) and standard formats (camt.053).
- No AI at runtime. AI is a development tool that drafts and maintains blueprints from sanitized
  samples; importing is deterministic and repeatable.
- Keep raw: every imported file is archived unchanged, so history can be re-imported when a
  blueprint improves.
- Money is Decimal plus ISO currency. Never float. Convert currencies only at reporting time.
- Integration tests over unit tests. Format correctness is proven by maintainer-approved golden
  outputs, never by expectations an agent invented.

## Public and private
- `docs/` and the code are committed and public. They stay generic: no list of the institutions
  the household uses, no account details, no household-specific roadmap.
- `private/` is gitignored by this repo. It is its own local git repository with no remote, so it
  is versioned but never leaves the machine. It holds:
  - `private/docs/`: which sources are in use, one source descriptor per source, and the named
    architecture diagrams.
  - `private/blueprints/`: blueprints for institution-specific export formats.
  - `private/fixtures/`: sanitized samples and approved golden outputs, per blueprint version.
- Agents read `private/` locally; `.worktreeinclude` copies it into agent worktrees.
- Nothing in either place contains real account numbers, IBANs, balances or transactions. Real
  exports and the database live only in the famfin home.

## Security requirements
- S1 famfin stores no credentials. The owner logs in to each institution and downloads exports.
- S2 Config, inbox, archive and database live in the famfin home: `FAMFIN_HOME` or
  `platformdirs.user_data_dir("famfin", appauthor=False)`. Layout: `config/`, `inbox/`,
  `archive/`, `data/famfin.db`. The app refuses a home inside a git working tree. The inbox may
  live elsewhere (`inbox` in `famfin.toml`, see Configuration); it follows the same git rule.
- S3 Real exports never enter the repo tree. Only sanitized samples go to `private/fixtures/`.
- S4 `private/` is never committed to the public repo: it is gitignored and a pre-commit check
  rejects any path under it.
- S5 No real identifiers in docs, logs or error messages. Account identifiers are matched by
  suffix and shown masked (for example `****567`).
- S6 XML is parsed with `defusedxml`. The XML inside xlsx workbooks is parsed by `openpyxl`, which
  goes through `defusedxml` while `openpyxl.DEFUSEDXML` is true; famfin refuses to read a workbook
  when that is disabled (for example by `OPENPYXL_DEFUSEDXML=False`). Workbooks are opened read-only and
  refused above a size limit (20 MiB, and 200 MiB uncompressed).
- S7 The web UI binds to 127.0.0.1 only and accepts only Host headers `127.0.0.1:<port>` and
  `localhost:<port>` (DNS-rebinding protection, for example Starlette `TrustedHostMiddleware`).
- S8 AI tooling sees code, blueprints and sanitized samples only, never the famfin home.

## Layout
```
src/famfin/
  domain/        canonical model: Money, Source, Account, Transaction, snapshots, ImportBatch
  ports/         Protocols: FileStore, BlueprintStore, Parser, LedgerRepository, AccountResolver, FxRates,
                 Clock (`today()`, injected so reports are testable)
  blueprints/    Blueprint model (pydantic), loader, interpreters: delimited, xml, xlsx
  parsers/       code parsers for standard formats: camt053
  app/           ImportService, ParserRegistry, processors, ReportService
  adapters/      filesystem store, SQLite repository
  config/        famfin home resolution and guard, TOML config loader
  cli/           typer commands
  web/           FastAPI app (v0.3): Jinja2 templates, vendored Chart.js, no build step, no external requests
private/         gitignored, local git: docs/, blueprints/, fixtures/
```

## Configuration
- Files in `<home>/config/`: `famfin.toml` (base currency, household members, blueprint
  directories, inbox), `banks.toml`, `cards.toml`, `investments.toml`, `other.toml` (receipts and reference
  data). `famfin init` creates the home and copies `config.example/`; it never overwrites.
- Each category file holds one table per source, keyed by an owner-chosen id:
  `name`, `country`, `blueprints` (format ids this source exports in), and `[[<id>.accounts]]` with
  `alias`, `owner` (a member of `household.members`, or `joint`), `currency` and `match` (the
  identifier suffix that links rows in an export to this account). An account may set `kind` (free text; defaults
  by category). The account id is `<source id>-<alias slug>` and must be unique across all sources.
- Joint accounts: `owner = "joint"` marks an account shared by the household; `joint` cannot be a
  member name. A joint account may set `share`, the fraction of it counted in each member's view:
  0 < share <= 1, default 0.5, allowed only on joint accounts. `share` is a TOML number or a
  string; it is read through its decimal text (`0.3` is exactly 0.3), never as a binary float.
  Violations fail loading with the file, section and field, never the value. The share is
  configuration, not ledger data: it lives on `Account.share` (None when not joint) and reports
  take it from the configured accounts; a joint account known only to the ledger (share None) counts at the default 0.5, applied by one domain helper used by both the loader and the reports.
- `famfin.toml` also holds `schema_version`, the config version (currently 1; not the database
  `user_version`). In `other.toml` a source may set
  `category` to `receipts`, `reference_data` (default) or `payment_account`; the other files take
  their category from the file name (banks, cards, investments = broker).
- `famfin.toml` may set `inbox = "<path>"` (default `<home>/inbox`). `~` is expanded and a
  relative path resolves against `<home>/config/`. The archive always stays in the home. Importing
  from the inbox fails with a one-line message naming the configured path when the inbox does not
  exist or is not a folder (nothing is created), is inside a git working tree, or is inside the
  home other than `<home>/inbox` itself (so not the home, `config/`, `data/` or `archive/`). The
  setting is read only when importing from the inbox: a bad value never blocks `famfin import
  <file>`, `serve` or the blueprint commands. A path that cannot be resolved (for example an
  unknown `~user`) is reported as `famfin.toml: inbox: cannot resolve path`; a value that is not a
  non-empty string fails the same way. An unreadable inbox folder is reported as one line naming
  the configured path.
- `famfin.toml` lists `blueprint_dirs`; built-in blueprints and standard-format parsers are always
  available. A typical setup points one entry at the repo's `private/blueprints/`.
- `config.example/` contains no real sources; it shows one fictional source per category.

## Canonical model
- Money(amount: Decimal, currency: str)
- Source(id, name, category: SourceCategory, country, blueprints)
- SourceCategory: BANK, CARD, PAYMENT_ACCOUNT, BROKER, RECEIPTS, REFERENCE_DATA
- Account(id, source_id, alias, owner, currency, kind, share: Decimal | None)
- Transaction(id, account_id, booking_date, value_date, amount: Money, original_amount: Money | None,
  description, counterparty, reference, fingerprint, category_id, transfer_id, batch_id)
- BalanceSnapshot(account_id, as_of, balance: Money, batch_id)
- PositionSnapshot(account_id, as_of, instrument: Instrument, quantity, price: Money,
  market_value: Money, cost_basis: Money | None, batch_id)
- Instrument(symbol, isin | None, asset_class, currency)
- AccountValuation(account_id, as_of, total_value: Money, cost: Money | None, batch_id): one total
  for an account on a date, from a source without per-instrument positions (it reports the value
  of the whole account, cash included). `total_value` and `cost` share one currency.
- ImportBatch(id, file_sha256, file_name, blueprint_id, blueprint_version, imported_at, counts,
  warnings, period: (start, end) | None); counts cover transactions, balances, positions, rates and
  valuations. `period` is the first and last day the export covers, when the blueprint declares a
  `[period]` section (docs/blueprints.md); it is informational and never changes what is stored.
- FxRate(as_of, from_currency, to_currency, rate: Decimal, batch_id): 1 unit of from_currency =
  rate units of to_currency
- Category(id, name, parent_id), Transfer(id, outgoing, incoming), Receipt(id, file, date, total, transaction_id) (v0.4+)

Identity rules:
- A file is imported once per (file_sha256, blueprint_id, blueprint_version). Re-importing the same
  file is a no-op that reports "already imported".
- Transactions are deduplicated across overlapping exports by `fingerprint`
  (account, booking date, amount and currency, normalized description) plus an occurrence counter for genuine
  same-day duplicates within one file. Deduplication applies to transactions only. The
  Deduplicator only assigns fingerprints and ids; the ledger inserts with
  `ON CONFLICT (fingerprint) DO NOTHING` and the inserted and skipped counts come from the
  database. The batch stores the inserted count and reports skipped rows as a warning.
- Snapshots are unique per (account, as_of, instrument including ISIN) for positions and per
  (account, as_of, currency) for balances (brokers report cash per currency) and per
  (account, as_of) for valuations. A newer import
  replaces the whole snapshot of every (account, as_of) it contains (last writer wins): rows of
  that snapshot missing from the newer import are removed. Snapshots are replaced, never
  deduplicated.
- Snapshot coverage: `snapshot_coverage` records, per (account, kind positions, balances or
  valuations, as_of), that an import covered that snapshot, even when it holds no rows. A file
  that holds an account's balances but no positions records an empty positions snapshot at the
  newest date the file has for that account (and the reverse, and likewise for valuations), only
  for kinds the blueprint produces; an account with no snapshot records in a file covers
  nothing. A covered date replaces the rows of that
  (account, kind, as_of), so a sold-out account stops showing old positions. Readers take the
  latest covered date on or before the date asked, then its rows (possibly none).
- FX rates are unique per (as_of, from_currency, to_currency) and are not tied to an account. A
  newer import replaces the stored rate (upsert). Within one file identical duplicates collapse
  (multi-statement files repeat the table); two different rates for the same key fail the file,
  the reason naming the pair and date, never the rate. `rate` must be greater than 0,
  currencies are 3 letters, uppercased, and from and to must differ.
- In v0.3 only blueprint exports supply rates. v0.4 (dedicated FX sources) adds a source
  priority so the stored result does not depend on import order.

### Currency conversion
A blueprint may produce a `rates` record type (as_of, from_currency, to_currency, rate), where
1 unit of from_currency = rate units of to_currency. Reports convert at report time with the
`FxRates` port; reports convert each snapshot at its own `as_of` date:
- Same currency: exactly 1.
- Otherwise whichever is newer of the latest direct rate and the inverse of the latest reverse
  rate, both on or before the date; the direct rate wins a tie. No cross rates in v0.3.
- If the rate used is more than 7 days older than the valuation date (the stale-account
  threshold), the converted value is still shown and a warning names the pair and the rate's
  date.
- A missing rate leaves the converted value empty, adds a warning naming the currency pair and
  date, and marks the total as incomplete. It is never dropped silently and never treated as 1.
- Reports convert each snapshot at its own `as_of` date; an unconverted amount is excluded from
  the total and every breakdown.

### Planned model changes (v0.4): transaction types

v0.1 has one `Transaction` type for money movements. From v0.4, when the broker's trade and
cash-activity sections are imported, `Transaction` becomes an abstract base with two concrete
types. Everything that only needs "money in and out of an account" (cash flow, balance checks,
net worth changes) works on the base; type-specific views use the subtype.

- Transaction (abstract base): id, account_id, booking_date, amount: Money (signed net cash effect
  on the account), description, external_id | None, fingerprint, batch_id.
- CashTransaction(Transaction): kind: CashKind, value_date, original_amount: Money | None,
  counterparty, reference, instrument: Instrument | None (for dividends and withholding tax),
  category_id, transfer_id.
- CashKind: PAYMENT, CARD, TRANSFER, DEPOSIT, WITHDRAWAL, DIVIDEND, WITHHOLDING_TAX, INTEREST,
  FEE, OTHER.
- Trade(Transaction): instrument: Instrument, side: BUY | SELL, quantity, price: Money,
  commission: Money, settle_date, realized_pnl: Money | None. `amount` is the trade's net cash
  (proceeds or cost including commission), so a trade is never stored a second time as a
  CashTransaction.

Rules:
- Deduplication key: `external_id` when the blueprint maps one (for example a trade or transaction
  id), otherwise `fingerprint` with occurrence counter. Brokers and camt.053 provide ids; many
  bank and card CSV exports do not.
- Only CashTransactions are categorized and matched as transfers. Trades are investment activity,
  not spending.
- Realized gains come from the source (`realized_pnl`) where provided; famfin does not recompute
  cost basis in v0.4.
- Python: frozen dataclasses with `kw_only=True`; code dispatches on the concrete type with
  `match`, not scattered `isinstance` checks.
- Storage: class-table inheritance. `transactions` holds the base columns plus a `type`
  discriminator; `cash_transactions` and `trades` hold the type-specific columns, one row per
  transaction id. Cash-flow queries read `transactions` only.
- Migration from v0.1: existing rows become CashTransactions (kind inferred or OTHER); database
  schema version 4, upgraded from version 1, 2 or 3.

## Storage
- SQLite through SQLAlchemy Core (no ORM). All tables are `Table` objects on one `MetaData` in
  `adapters/sqlite_schema.py`; queries are composed with `select().where()`, never built as strings.
- Money amounts and quantities use the `DecimalText` type: TEXT in SQLite, `Decimal` in Python,
  exact round trip, float rejected. Never `Numeric` or `Float`.
- `PRAGMA user_version` holds the database schema version (3) and `PRAGMA foreign_keys=ON` is set
  on every connection. A database with a newer version is refused.
- SQLite 3.35 or newer is required (`INSERT ... RETURNING` counts inserted transactions); older
  versions are refused with a clear error.
- `fx_rates` table (v0.3) keyed by (as_of, from_currency, to_currency). A version-1 database is
  upgraded to 2 on open in one transaction (create `fx_rates` and `snapshot_coverage`, backfill
  coverage from the dates of existing positions and balances, then set `user_version = 2`).
  A version-2 database that lacks `snapshot_coverage` gets it created and backfilled the same way
  on open.
- Version 3 adds the `valuations` table, keyed by (account_id, as_of), with `total_value`
  (DecimalText), `currency`, `cost` (DecimalText, nullable), `cost_currency` (nullable) and
  `batch_id`, and the nullable TEXT columns `batches.period_start` and `batches.period_end`
  (ISO dates). A version-1 or version-2 database is upgraded to 3 on open in one transaction
  (create the missing tables, `ALTER TABLE batches ADD COLUMN` for the two period columns, run the
  coverage repair above, then set `user_version = 3`); all data is kept. A newer version is
  refused.
- `save_batch` runs in one transaction: batch row, accounts, transactions, then the batch counts
  are updated to what was actually inserted, and each (account, as_of) snapshot present is
  deleted and re-inserted (positions, balances and valuations), and the batch's snapshot coverage
  is recorded. Database errors surface as `LedgerError`.

## Blueprints
Full format in `docs/blueprints.md`. In short:
- One TOML file per format version: `<format-id>@<version>.toml`, validated by the `Blueprint`
  pydantic model. `famfin blueprints schema` writes a JSON Schema for editor validation.
- Kinds: `delimited` (CSV, TSV), `xml` and `xlsx` (spreadsheet workbooks, read-only, cached cell
  values). PDF is out of scope until a source needs it.
- Record types a blueprint may produce: transactions, balances, positions, rates and valuations.
  It may also declare an optional `[period]` section (the days the export covers; xlsx only for
  now, see Import flow and `docs/blueprints.md`).
- A blueprint declares how to detect its files, how to read them, how to find the account, how
  fields map to the canonical model, and validation rules.
- Versions are immutable once approved. A changed export gets a new version; old versions stay so
  archived files can still be re-imported.
- Detection tries the newest version of each blueprint first. A file that matches no blueprint, or
  fails validation, is left in the inbox with a clear message naming what did not match.

## Blueprint lifecycle (AI at development time only)
1. The owner downloads a new or changed export and runs `famfin import`; it reports no match or a
   validation failure.
2. The owner creates a sanitized sample (v0.1 by hand; `famfin blueprints sample` from v0.2): same
   structure, encoding and quirks, with fictitious names, identifiers and amounts. It goes to
   `private/fixtures/<format-id>/<version>/`.
3. A coding agent drafts the blueprint from the sanitized sample and the source descriptor.
4. `famfin blueprints test <id>` parses the sample and prints the canonical rows. The owner also runs
   it against the real export in the inbox, in their own terminal, and compares with the bank's view.
5. `famfin blueprints approve <id>` stores the canonical output of the sample as
   `expected.json`, the golden output for regression tests.
6. The owner commits blueprint and fixtures in the `private/` git repository and imports for real.

## Import flow
`famfin import` processes every file in the inbox (`<home>/inbox/` unless configured):
hash → skip if already imported → detect blueprint → parse → validate → in one database transaction
save the ImportBatch, records and snapshots → run processors → move the file to
`<home>/archive/<source>/<yyyy>/` → print a summary with counts and warnings.
`famfin import <file> --blueprint <id>@<n>` forces a blueprint.

Details:
- Order: hash, detect (or the forced blueprint), already-imported check, parse and validate,
  resolve accounts, deduplicate, save, archive. Each file is independent: a failure never stops
  the others, and `famfin import` exits 1 if any file failed.
- Already imported: a file whose (sha256, blueprint id, version) is stored is reported as
  "already imported" and left exactly where it is. It is neither archived again nor deleted, so
  an import never removes a file it did not just store; the owner deletes the duplicate.
- Source and account resolution: the candidate sources are the configured sources whose
  `blueprints` list contains the blueprint id; when the blueprint's own `source` is among them,
  only that one. Each account found in the file is matched by suffix against the `match` of the
  candidates' accounts (a blueprint with a fixed `alias` resolves by alias), and exactly one
  account must match. No candidate source, no match or several matches fail the file; the
  message shows only the masked identifier (`****567`), and the raw identifier is never
  printed, logged or stored. The file is archived under the resolved account's source id.
- Duplicate snapshot rows: two positions with the same (account, as_of, symbol, currency, isin),
  two balances with the same (account, as_of, currency) or two valuations with the same
  (account, as_of), fail the file; lots are not merged. The reason names the record type, date
  and symbol or currency, never amounts.
- Isolation: every file is handled separately and any unexpected error is reported as that file
  failing (by exception type name only); the summary always prints.
- Archive failure: if the batch is saved but the file cannot be moved, the file is reported as
  imported with a warning to move it manually.
- Failure: the file stays in the inbox with a one-line reason that names what did not match
  (never cell values).
- Transactions get an occurrence counter per identical (account, booking date, amount and
  currency, normalized description) in file order, so genuine same-day duplicates are kept while rows
  already stored by an overlapping export are dropped. The count of skipped rows is a batch warning.
- Rates in a file are upserted by (as_of, from_currency, to_currency); the batch stores the number
  of rates written (inserted or updated). A file without accounts (rates only) is archived under
  the blueprint's declared source if it is a candidate, else the only candidate source; with
  several candidates the file fails.
- Positions, balances and valuations in a file replace the stored snapshot of each (account,
  as_of) they contain; snapshot coverage (Identity rules) also replaces an empty snapshot, for
  example the positions of a sold-out account or the valuation of an account whose export now
  holds balances only.
- The export period (a blueprint's `[period]` section) is stored on the batch and shown by the
  batches list; it is not used to decide archive years or what is replaced. Only xlsx blueprints
  can declare it for now: a `[period]` section in an xml or delimited blueprint is rejected when
  the blueprint loads. A period whose start is after its end fails the parse, naming the
  `[period]` section and never the values.
- `famfin show positions --date D` shows, per account, the latest snapshot on or before D.
- Archive year: the year of the latest record date in the file (as_of or booking date; rate and
  valuation dates count too).
- File names are masked in the stored batch and in output: every run of 5 or more digits keeps
  only its last 3 (`statement_12345678.xml` becomes `statement_****678.xml`). The archived file
  keeps its original name.

`famfin blueprints approve <id>` (newest version, or `<id>@<n>`) parses the version's fixture
sample (`<blueprint dir>/../fixtures/<id>/<n>/sample.*`, or `--fixtures <root>`), writes
`expected.json` next to it and changes the blueprint's `status = "draft"` line to `"approved"` by
a textual edit; both files are written to temporary names and renamed, the status last, and
`expected.json` is removed if that fails. It refuses when the blueprint is already approved, `expected.json` exists or the fixture folder
holds more than one `sample.*`, and reminds the owner to commit in the private repository.

Processors, in order (each a class behind the `Processor` port):
deduplicate → match transfers (v0.4) → categorize by rules (v0.4) → match receipts (v0.5).

## Views (v0.3)
Local web pages, read-only on the ledger.
- All values are in the base currency from `famfin.toml`. Every page shows "data as of" (the
  latest snapshot date shown) and flags accounts whose latest snapshot is more than 7 days older
  than the date shown (today by default, from the injected Clock). Accounts are shown by alias; identifiers only
  masked (S5).
- Person selector: every page has a Household view (default) and one view per member, chosen with
  the query parameter `?member=<name>` (plain links in the header, no script needed; nav links and
  the chart's call to `/api/v1/net-worth/series?range=..&member=..` keep it). An unknown member
  gets 404 with a fixed message that does not echo the input.
  - Household view: every account once at 100%, whatever its owner.
  - Member view: the member's own accounts at 100% plus joint accounts at their `share`. Every
    amount of a joint account (values, cost, gain, quantity, balances, totals, allocations,
    by-currency and series points) is multiplied by the share in Decimal, without rounding in the
    service; a joint holding's quantity is scaled too (price unchanged, so quantity times price
    still equals value); holdings' share of portfolio is computed within the view. Joint rows are labelled
    "joint" (with the share as a percentage in a member view). The stale, not-included and warning
    lists cover only accounts in the view, and "by owner" appears only in the Household view.
    A member's net worth series has a point only on dates when an account in that view has a
    snapshot, so it does not start with zero-total points from other members' earlier data.
- Net worth: total; by owner; by type (investments = market value of positions; cash = all
  balance snapshots, including cash held at a broker; an account with a valuation counts
  its total value instead, see "Account valuations" below); by currency. Line chart in the base
  currency with a date axis, hover value, change over the selected range; ranges 1M, 3M, YTD,
  All. One point per date on which any snapshot exists; each point sums the latest snapshot per
  account on or before that date. "Latest snapshot" is taken per (account, record type): the
  latest positions snapshot and the latest balance snapshot of each account, each on or before
  the date. Stale accounts keep contributing their latest values and are flagged. Configured
  accounts with no snapshot on or before the date shown are listed as "not included in net worth" (for example
  card accounts that only import transactions).
- Investments: holdings per account with symbol, quantity, price, value in base currency, cost,
  unrealized gain (amount and %; empty when the source gives no cost basis) and share of
  portfolio. Allocation by asset class and by currency.
  - Gain colours: gain amount and gain % have the CSS class `gain-pos` above zero and `gain-neg`
    below zero, chosen on the server from the Decimal sign; zero or empty is neutral. The minus
    sign stays, so colour is never the only signal.
  - Source tabs: "All" (default) first, then one tab per source with at least one holding row
    (positions or an account valuation) in the current member view, ordered by source name and
    labelled with the configured name (the id when the name is unknown). Tabs are plain links
    `/investments?source=<id>` that keep `member`; on this page the member links keep `source`
    (other pages do not take it). A `source` that is neither configured nor known to the ledger
    gets 404 with a fixed message that does not echo the input; a known source with no holdings in
    the view shows an empty state. The report service does the filtering (`holdings(..., source=)`):
    total, rows, allocations, warnings, stale list, data-as-of and share of portfolio cover only
    that source's accounts. Each row names its source in a "held at" column.
  - Pie chart per tab: one slice per holding row by base value, largest first, labelled with the
    symbol (the account alias for an account valuation row). Rows without a base value (no rate)
    and rows with a value of zero or less are left out, each group with a note ("N holdings
    without a rate are not shown"). With more than 12 rows (`MAX_PIE_SLICES`) the 11 largest stay
    and the rest are grouped into one "Other" slice. Tooltips and legend show server-formatted
    amount and percentage; the data reaches the page as a `<script type="application/json">`
    block read by a static script, so the CSP is unchanged (no inline script). Colours come from
    a fixed palette in `app.css`. Without JavaScript the table holds everything.
- Account valuations: for an account with a covered valuation on or before the date shown, the
  valuation is the account's value and wins over everything else stored for it:
  - Net worth counts `total_value` only, never plus the account's balance. By type, cash is the
    account's latest balance on or before the valuation's date, converted at the valuation's
    date like the total (none means zero), and investments is `total_value` minus that cash. A
    balance newer than the valuation does not change the split (the cash view still lists it). By owner and by currency use the total (by currency, the
    valuation's currency). If the total or any of the balances has no rate, the whole account is
    excluded with the usual warning and incomplete flag, never treated as 1.
  - Positions of that account are ignored in net worth and in the investments view; a valuation
    wins.
  - The investments view has one row per such account, labelled "account value", with no
    quantity or price (shown as a dash): value = total value minus cash, cost = cost minus cash
    (empty when the valuation has no cost), unrealized gain = value minus that cost, gain % =
    gain divided by that same cost (cost minus cash, not the original cost) when it is above zero, and its share of the portfolio within the
    view. Allocation by asset class has a separate bucket "account valuation" for these rows; by
    currency they use the valuation's currency.
  - The cash view lists the account's balance like any other.
  - Member and joint scaling multiplies total value, cost and cash by the account's weight;
    conversion happens at the valuation's `as_of`; stale accounts, not-included accounts, "data as
    of" and the net worth series (a point on every valuation date) include valuation dates. A valued
    account is dated by its valuation alone (its older positions snapshots are left out of "data as
    of" and the stale list), and an empty covered valuation snapshot does not date an account
    that is valued by its positions.
- Cash: balance per account and currency, value in base currency, age of the latest import for
  that account.
- Conversion follows "Currency conversion"; an incomplete total is labelled as such and the
  warnings are listed on the page.
- Each snapshot is converted at its own `as_of` date, so a stale account keeps the rate of its
  snapshot date. An amount without a rate is excluded from the total and from every breakdown.
- A cost basis without a rate leaves the gain empty and adds a warning, but does not mark the
  total incomplete, because cost is in no total.
- A broker or account with balances in several currencies shows one cash row per currency.
- "Age of the latest import" is the time since the newest batch that wrote rows (transactions,
  balances, positions or valuations) for the account; a re-import whose rows were all skipped as duplicates
  does not count.
- Report results are value objects: `NetWorth` (totals and breakdowns), `NetWorthPoint` (as_of,
  total, complete), `Holdings` and `CashView`, each carrying its warnings and an incomplete flag.

## CLI (v0.1)
- famfin init
- famfin import [<file>] [--blueprint <id>@<n>]
- famfin batches list (shows each batch's export period when it has one)
- famfin show positions [--date YYYY-MM-DD] [--account <alias>]
- famfin serve [--port N] (v0.3): web UI, default port 8000, always bound to 127.0.0.1 with the
  Host check of S7
- famfin blueprints list | validate | test <id|id@n> [--file <path>] [--fixtures <dir>]
  | approve <id> | schema [--output <path>]
  - `list`, `validate` and `test` take a repeatable `--dir <path>` for extra blueprint directories.
    Blueprint directories are the built-ins, then `blueprint_dirs` from `famfin.toml` (relative
    paths resolve against `<home>/config/`), then `--dir`. Without a famfin home or `famfin.toml`
    only built-ins and `--dir` are used, with a note.
  - `validate` exits 1 on an invalid blueprint, an unreadable `famfin.toml` or a configured
    blueprint directory that does not exist; the other commands only warn.
  - `test <id>` uses the newest version (or `id@n`); without `--file` it parses
    `<blueprint dir>/../fixtures/<id>/<version>/sample.*` (`--fixtures <dir>` replaces
    `<blueprint dir>/../fixtures`) and prints the canonical JSON (docs/blueprints.md).

## Roadmap
- v0.1 import engine, blueprint model and interpreters (delimited, xml), SQLite, first broker
  source: end-of-day positions from an XML activity report
- v0.2 bank and card sources from CSV exports: transactions, balances, deduplication; sanitizer tool
- v0.3 local web UI (net worth, investments, cash) plus FX rates from `rates` sections in blueprint
  exports
- v0.4 transfer matching, rule-based categories, the transactions view, FX rates from downloaded
  rate files (dedicated FX sources, with a source priority), multi-currency reports; transaction
  types Trade and CashTransaction (see "Planned model changes") with the
  broker's trade and cash-activity sections (dividends, withholding tax, deposits, fees) in a new
  blueprint version; investment views: trade history, realized gains, dividends, fees, performance
  net of deposits
- v0.5 receipts from a synced folder, house-expense views, further sources
- Later, optional: automated downloaders that only drop files into the inbox
