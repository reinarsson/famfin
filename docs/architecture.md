# famfin architecture

Local-first household finance dashboard. The owner downloads export files; famfin imports them
with versioned blueprints into one standard model and shows them on a local web page. Code is
public; financial data never leaves the owner's machine, and famfin holds no credentials.
`docs/SPEC.md` is the source of truth for behaviour; this document gives the overview with generic
source types and the class names used in the code. The diagram naming the real institutions is in
`private/docs/architecture.md`.

Diagrams are [Mermaid](https://mermaid.js.org) and render on GitHub; in VS Code install the
"Markdown Preview Mermaid Support" extension.

**Legend:** solid boxes exist in the code (v0.1). Dashed boxes, and classes marked `planned`, are
on the roadmap; the version is in the label.

## 1. System context

```mermaid
flowchart LR
    subgraph institutions["Institutions: owner logs in and downloads"]
        direction TB
        brokers["Brokers<br/>XML or CSV reports · v0.1"]
        banks["Banks<br/>CSV · camt.053 · v0.2"]
        cards["Card providers<br/>CSV · v0.2"]
        payment["Payment accounts<br/>CSV · camt.053 · v0.2"]
        fxsrc["Central bank FX rates<br/>CSV · v0.4"]
        receipts["Receipt store<br/>synced folder · v0.5"]
    end

    owner(["Owner"])

    subgraph machine["Owner's machine"]
        subgraph home["famfin home: real data"]
            inbox[("inbox/")]
            archive[("archive/")]
            db[("data/famfin.db")]
        end
        famfin["famfin<br/>import engine + CLI"]
        web["Local web UI · v0.3<br/>household browsers on 127.0.0.1"]
        private["private/ · local git<br/>blueprints · sanitized fixtures · descriptors"]
    end

    owner -->|"downloads exports"| institutions
    owner -->|"saves files"| inbox
    inbox --> famfin
    private -->|"blueprints"| famfin
    famfin --> db
    famfin --> archive
    web --> db

    classDef planned stroke-dasharray: 5 5
    class banks,cards,payment,fxsrc,receipts planned
```

## 2. Hexagonal structure

```mermaid
flowchart TB
    subgraph driving["Driving adapters"]
        cli["CLI (typer)<br/>init · import · batches · show · blueprints"]
        web["Web UI (FastAPI, 127.0.0.1)<br/>serve"]
    end

    subgraph app["Application"]
        importsvc["ImportService<br/>hash → detect → parse → validate<br/>→ fingerprint → save → archive<br/>uses ParserRegistry and Deduplicator"]
        registry["ParserRegistry<br/>parser per blueprint kind"]
        dedup["Deduplicator<br/>fingerprints for transactions"]
        processors["Processors · v0.4+<br/>transfers · categories · receipts"]
        approval["ApprovalService<br/>blueprints approve"]
        reports["ReportService<br/>net worth · holdings · cash<br/>PositionListing (ledger only)<br/>result objects in app/report_models.py"]
    end

    subgraph core["Domain and ports: no I/O, no frameworks"]
        domain["Canonical model<br/>Money · Source · Account · Transaction · Instrument<br/>BalanceSnapshot · PositionSnapshot · AccountValuation · ImportBatch"]
        ports{{"Ports (typing.Protocol)<br/>FileStore · BlueprintStore · Parser<br/>LedgerRepository · AccountResolver · FxRates · Clock"}}
    end

    subgraph driven["Driven adapters"]
        fs["FilesystemStore<br/>inbox · archive · sha256"]
        bpstore["BlueprintLoader<br/>TOML: built-in + blueprint_dirs"]
        interp["DelimitedParser · XmlParser<br/>blueprint interpreters"]
        camt["camt.053 parser<br/>v0.2"]
        sqlite["SqliteLedgerRepository<br/>SQLAlchemy Core on SQLite"]
        resolver["ConfigAccountResolver<br/>identifier suffixes from config"]
        fx["LedgerFxRates<br/>reads stored rates · v0.3"]
        fxsrcadapter["Rate-file source<br/>v0.4"]
        clock["SystemClock"]
    end

    cli --> importsvc
    cli --> approval
    cli --> reports
    web --> reports
    app -->|"uses model and ports"| core
    driven -->|implements| ports

    classDef planned stroke-dasharray: 5 5
    class camt,processors,fxsrcadapter planned
```

## 3. Import flow: `famfin import`

```mermaid
sequenceDiagram
    actor Owner
    participant CLI as famfin CLI
    participant Svc as ImportService
    participant FS as FileStore
    participant BP as BlueprintStore
    participant P as Parser
    participant AR as AccountResolver
    participant Dd as Deduplicator
    participant Repo as LedgerRepository

    Owner->>FS: save downloaded export in inbox/
    Owner->>CLI: famfin import
    CLI->>Svc: import_inbox()
    Svc->>FS: list_inbox()
    loop each file
        Svc->>FS: sha256(file)
        Svc->>BP: detect_with_reason(file), or the forced id@version
        alt a blueprint matches
            Svc->>Repo: batch_exists(sha256, id, version)?
            Note over Svc,Repo: already imported: skipped, file stays
            Svc->>P: parse(file, blueprint) via ParserRegistry
            P-->>Svc: ParseResult (records, account identifiers, warnings)
            Svc->>AR: resolve each account identifier
            Svc->>Dd: deduplicate(transactions, batch): assign fingerprints
            Svc->>Repo: save_batch(batch, transactions, balances, positions, rates, valuations)
            Note over Repo: one database transaction. Transactions inserted,<br/>known fingerprints skipped. Positions, balances and valuations<br/>replace the account's day. Rates upserted
            Repo-->>Svc: SaveResult (inserted, skipped)
            Svc->>FS: archive(file, source, year)
        else no match, validation failed or account not resolved
            Note over Svc,FS: file stays in inbox with a reason (no values shown)
        end
    end
    CLI-->>Owner: one line per file: imported, skipped or failed, with counts
```

## 4. Blueprint lifecycle: AI at development time only

```mermaid
flowchart TB
    new["New or changed export"] --> try["famfin import"]
    try -->|"matched and valid"| done["Imported"]
    try -->|"no match or validation failed"| sample["Owner makes a sanitized sample<br/>private/fixtures/id/n/"]
    sample --> draft["Agent drafts blueprint id@n<br/>status = draft"]
    draft --> check["famfin blueprints validate + test<br/>on the sample"]
    check --> real["Owner tests against the real export<br/>in own terminal, output not shared"]
    real -->|"wrong"| draft
    real -->|"correct"| approve["famfin blueprints approve<br/>expected.json becomes the golden output"]
    approve --> commit["Commit in the private/ git repository"]
    commit --> try
```

## 5. From files to reports

```mermaid
flowchart LR
    files["Export files<br/>inbox/"] --> detect["Detect blueprint<br/>newest version first"]
    detect --> parse["Parse<br/>interpreter + blueprint"]
    parse --> validate["Validate<br/>required fields · min rows"]
    validate --> resolve["Resolve accounts<br/>suffix match"]
    resolve --> tx["Transactions<br/>fingerprint + occurrence<br/>insert, skip known"]
    resolve --> snap["Positions, balances and valuations<br/>replace the account's day"]
    tx --> store[("Ledger<br/>SQLite")]
    validate --> rates["FX rates<br/>not tied to an account<br/>upsert by pair and date"]
    snap --> store
    rates --> store
    store --> transfers["Match transfers<br/>v0.4"]
    transfers --> categorize["Categorize by rules<br/>v0.4"]
    categorize --> receipts["Match receipts<br/>v0.5"]
    store --> report["ReportService<br/>FX at report time<br/>LedgerFxRates"]
    report --> ui["Web UI<br/>net worth · investments · cash"]

    classDef planned stroke-dasharray: 5 5
    class transfers,categorize,receipts planned
```

Deduplication applies to transactions only. Snapshots have a natural identity (account, date,
instrument or currency); re-importing a day replaces it, so a position sold since the last import
disappears instead of lingering. A broker without per-instrument positions yields one
`AccountValuation` per account and date, replaced the same way. In reports an account's valuation
wins over its positions and its balance is split out as cash, so cash is never counted twice. The
optional export period of a blueprint is stored on the batch only.

## 6. Trust boundaries

```mermaid
flowchart TB
    coding_ai["Coding agents (Claude Code)"]
    github["GitHub, public repo<br/>code · CI · secret scanning"]

    subgraph local["Owner's machine"]
        subgraph repo["famfin working tree"]
            code["Code · docs · config.example"]
            private["private/ · local git, no remote<br/>blueprints · sanitized fixtures · descriptors"]
        end
        subgraph home["famfin home: real data"]
            exports["Real exports<br/>inbox · archive"]
            db["Ledger database"]
            cfg["Config<br/>sources · account suffixes"]
        end
    end

    coding_ai -->|"read and edit"| code
    coding_ai -->|"draft blueprints from sanitized samples"| private
    code -->|"PRs via GitHub App bot"| github
    private -.-x|"gitignored + pre-commit check"| github
    coding_ai -.-x|"blocked by deny rules"| exports
    coding_ai -.-x|"blocked by deny rules"| db
```

famfin itself calls no AI and no institution. Enforcement, not just policy:
- the app refuses a famfin home inside a git working tree;
- `private/` is gitignored, has no remote, and a pre-commit check rejects any path under it;
- agent deny rules block the famfin home, and a hook blocks famfin commands without a temporary
  `FAMFIN_HOME`; agents push only through `scripts/agent_pr.sh`, gated by the pre-PR hook;
- gitleaks and GitHub push protection guard against accidental secrets.

## 7. Class model

### 7a. Domain model (`famfin.domain`)

```mermaid
classDiagram
    direction TB
    class Source {
        +id: str
        +name: str
        +category: SourceCategory
        +country: str
        +blueprints: tuple~str~
    }
    class SourceCategory {
        <<enumeration>>
        BANK
        CARD
        PAYMENT_ACCOUNT
        BROKER
        RECEIPTS
        REFERENCE_DATA
    }
    class Account {
        +id: str
        +source_id: str
        +alias: str
        +owner: str
        +currency: str
        +kind: str
        +share: Decimal | None
    }
    class ImportBatch {
        +id: str
        +file_sha256: str
        +file_name: str
        +blueprint_id: str
        +blueprint_version: int
        +imported_at: datetime
        +counts: dict
        +warnings: list~str~
        +period: Optional~tuple~date, date~~
    }
    class Transaction {
        +id: str
        +account_id: str
        +booking_date: date
        +value_date: date
        +amount: Money
        +original_amount: Optional~Money~
        +description: str
        +counterparty: Optional~str~
        +reference: Optional~str~
        +fingerprint: str
        +category_id: Optional~str~
        +transfer_id: Optional~str~
        +batch_id: str
    }
    class BalanceSnapshot {
        +account_id: str
        +as_of: date
        +balance: Money
        +batch_id: str
    }
    class AccountValuation {
        +account_id: str
        +as_of: date
        +total_value: Money
        +cost: Optional~Money~
        +batch_id: str
    }
    class PositionSnapshot {
        +account_id: str
        +as_of: date
        +instrument: Instrument
        +quantity: Decimal
        +price: Money
        +market_value: Money
        +cost_basis: Optional~Money~
        +batch_id: str
    }
    class Instrument {
        +symbol: str
        +isin: Optional~str~
        +asset_class: AssetClass
        +currency: str
    }
    class AssetClass {
        <<enumeration>>
        STK
        BOND
        OPT
        FUT
        FX
        FUND
        CRYPTO
        CASH
        OTHER
    }
    class Money {
        <<value object>>
        +amount: Decimal
        +currency: str
    }
    class FxRate {
        <<value object>>
        +as_of: date
        +from_currency: str
        +to_currency: str
        +rate: Decimal
        +batch_id: str
    }
    class Category {
        <<planned v0.4>>
        +id: str
        +name: str
        +parent_id: Optional~str~
    }
    class Transfer {
        <<planned v0.4>>
        +id: str
        +outgoing: Transaction
        +incoming: Transaction
    }
    class Receipt {
        <<planned v0.5>>
        +id: str
        +file: str
        +date: date
        +total: Money
    }
    Source --> SourceCategory
    Source "1" --> "*" Account
    Account "1" --> "*" Transaction
    Account "1" --> "*" BalanceSnapshot
    Account "1" --> "*" PositionSnapshot
    Account "1" --> "*" AccountValuation
    PositionSnapshot "*" --> "1" Instrument
    Instrument --> AssetClass
    ImportBatch "1" --> "*" Transaction : created
    ImportBatch "1" --> "*" BalanceSnapshot : created
    ImportBatch "1" --> "*" PositionSnapshot : created
    ImportBatch "1" --> "*" AccountValuation : created
    ImportBatch "1" --> "*" FxRate : created
    Transaction "*" --> "0..1" Category
    Transfer "1" --> "2" Transaction
    Receipt "*" --> "0..1" Transaction
    Transaction ..> Money
```

- `Account.match` (the identifier suffix) lives in the configuration, not in the domain;
  `ConfigAccountResolver` uses it to link rows in an export to an account.
- An `ImportBatch` records the blueprint it was read with as `blueprint_id` and
  `blueprint_version`; the `Blueprint` model itself is in `famfin.blueprints` (pydantic).

### 7b. Import pipeline (`famfin.app`, `famfin.ports`, `famfin.adapters`)

```mermaid
classDiagram
    direction TB
    class ImportService {
        +import_inbox(force_blueprint) list~ImportOutcome~
        +import_file(path, force_blueprint) ImportOutcome
    }
    class ImportOutcome {
        +file_name: str
        +status: imported, skipped or failed
        +batch: Optional~ImportBatch~
        +reason: str
    }
    class FileStore {
        <<port>>
        +list_inbox() list~Path~
        +archive(path, source_id, year) Path
        +sha256(path) str
    }
    class FilesystemStore
    class BlueprintStore {
        <<port>>
        +list_blueprints() list
        +load(id, version) Blueprint
        +newest(id) Blueprint
        +detect_with_reason(path) Blueprint, reason
    }
    class BlueprintLoader
    class ParserRegistry {
        +get(blueprint) Parser
    }
    class Parser {
        <<port>>
        +can_parse(blueprint) bool
        +parse(path, blueprint) ParseResult
    }
    class DelimitedParser
    class XmlParser
    class XlsxParser
    class Camt053Parser {
        <<planned v0.2>>
    }
    class ParseResult {
        +transactions: list~Transaction~
        +balances: list~BalanceSnapshot~
        +positions: list~PositionSnapshot~
        +rates: list~FxRate~
        +valuations: list~AccountValuation~
        +period: Optional~tuple~date, date~~
        +account_identifiers: dict
        +account_aliases: dict
        +warnings: list~str~
    }
    class AccountResolver {
        <<port>>
        +candidate_sources(blueprint_id, declared_source) list~str~
        +resolve(source_ids, raw_identifier) Optional~Account~
        +resolve_alias(source_ids, alias) Optional~Account~
    }
    class ConfigAccountResolver
    class Deduplicator {
        +deduplicate(transactions, batch) list~Transaction~
    }
    class LedgerRepository {
        <<port>>
        +save_batch(batch, transactions, balances, positions, rates, coverage, valuations) SaveResult
        +latest_rate(from_currency, to_currency, on_or_before) Optional~FxRate~
        +batch_exists(sha256, id, version) bool
        +list_batches() list~ImportBatch~
        +get_positions(as_of, account_id) list~PositionSnapshot~
        +get_balances(as_of, account_id) list~BalanceSnapshot~
        +get_valuations(as_of, account_id) list~AccountValuation~
        +get_coverage(as_of, kind) list~SnapshotCoverage~
        +snapshot_dates(start, end) list~date~
        +latest_import_per_account() dict~str, datetime~
        +accounts() list~Account~
    }
    class SqliteLedgerRepository {
        SQLAlchemy Core, DecimalText columns
    }
    class SaveResult {
        +transactions_inserted: int
        +transactions_skipped: int
    }
    class ApprovalService {
        +approve(blueprint, toml_path, sample) Path
    }
    class FxRates {
        <<port>>
        +rate(from_currency, to_currency, as_of) FxQuote | None
    }
    class Clock {
        <<port>>
        +today() date
    }
    class LedgerFxRates
    class SystemClock
    SystemClock ..|> Clock
    class ReportService {
        +positions(as_of, account_alias) list~PositionSnapshot~
        +account_aliases() dict
        +net_worth(as_of, member) NetWorth
        +net_worth_series(start, end, member) list~NetWorthPoint~
        +holdings(as_of, member) Holdings
        +cash(as_of, member) CashView
    }
    class NetWorth {
        <<value object>>
        +total: Money
        +by_owner: dict
        +by_type: dict
        +by_currency: dict
        +not_included: list~str~
        +stale_accounts: list~str~
        +data_as_of: date
        +complete: bool
        +warnings: list~str~
    }
    class NetWorthPoint {
        <<value object>>
        +as_of: date
        +total: Money
        +complete: bool
    }
    class Holdings {
        <<value object>>
        +rows: list
        +by_asset_class: dict
        +by_currency: dict
        +total: Money
        +complete: bool
        +warnings: list~str~
        +data_as_of: date
        +stale_accounts: list~str~
    }
    class CashView {
        <<value object>>
        +rows: list
        +total: Money
        +complete: bool
        +warnings: list~str~
        +data_as_of: date
        +stale_accounts: list~str~
    }
    class WebApp {
        <<driving adapter>>
        FastAPI on 127.0.0.1, read-only
    }
    ImportService --> FileStore
    ImportService --> BlueprintStore
    ImportService --> ParserRegistry
    ImportService --> AccountResolver
    ImportService --> Deduplicator
    ImportService --> LedgerRepository
    ImportService ..> ImportOutcome : returns
    ParserRegistry o-- "*" Parser
    Parser ..> ParseResult : returns
    FileStore <|.. FilesystemStore
    BlueprintStore <|.. BlueprintLoader
    Parser <|.. DelimitedParser
    Parser <|.. XmlParser
    Parser <|.. XlsxParser
    Parser <|.. Camt053Parser
    AccountResolver <|.. ConfigAccountResolver
    LedgerRepository <|.. SqliteLedgerRepository
    LedgerRepository ..> SaveResult : returns
    ApprovalService ..> Parser : parses the sample
    ReportService --> LedgerRepository
    ReportService --> FxRates
    ReportService --> Clock
    FxRates <|.. LedgerFxRates
    LedgerFxRates --> LedgerRepository
    WebApp --> ReportService
    ReportService ..> NetWorth : returns
    ReportService ..> NetWorthPoint : returns
    ReportService ..> Holdings : returns
    ReportService ..> CashView : returns
```

- **Parsers** are the only parsing code per file kind; everything source-specific is in a
  blueprint. `Camt053Parser` will be code because camt.053 is an ISO standard shared by many banks.
- **Deduplicator** is the only processor in v0.1; it runs before saving and only assigns
  fingerprints. The database skips known fingerprints. Transfer matching, categories and receipts
  (v0.4+) will run after saving, behind a common processor interface.
- **ApprovalService** backs `famfin blueprints approve`; `famfin blueprints test` parses a file
  with the chosen blueprint and prints the canonical rows.

### 7c. Planned: transaction types (v0.4)

```mermaid
classDiagram
    direction TB
    class Transaction {
        <<abstract>>
        +id: str
        +account_id: str
        +booking_date: date
        +amount: Money
        +description: str
        +external_id: Optional~str~
        +fingerprint: str
        +batch_id: str
    }
    class CashTransaction {
        +kind: CashKind
        +value_date: date
        +original_amount: Optional~Money~
        +counterparty: Optional~str~
        +reference: Optional~str~
        +instrument: Optional~Instrument~
        +category_id: Optional~str~
        +transfer_id: Optional~str~
    }
    class Trade {
        +instrument: Instrument
        +side: BUY or SELL
        +quantity: Decimal
        +price: Money
        +commission: Money
        +settle_date: date
        +realized_pnl: Optional~Money~
    }
    class CashKind {
        <<enumeration>>
        PAYMENT
        CARD
        TRANSFER
        DEPOSIT
        WITHDRAWAL
        DIVIDEND
        WITHHOLDING_TAX
        INTEREST
        FEE
        OTHER
    }
    Transaction <|-- CashTransaction
    Transaction <|-- Trade
    CashTransaction --> CashKind
    CashTransaction "*" --> "0..1" Instrument : dividends
    Trade "*" --> "1" Instrument
```

`amount` on the base is always the net cash effect on the account: cash-flow and balance views
work on `Transaction` alone. A trade's cash is not stored a second time as a cash transaction.
Storage uses one base table plus one table per type (see `docs/SPEC.md`, "Planned model changes").
