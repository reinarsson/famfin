# famfin architecture

Local-first household finance dashboard. The owner downloads export files; famfin imports them
with versioned blueprints into one standard model and shows them on a local web page. Code is
public; financial data never leaves the owner's machine, and famfin holds no credentials.
`docs/SPEC.md` is the source of truth for behaviour; this document gives the overview with generic
source types. The diagram naming the real institutions is in `private/docs/architecture.md`.

Diagrams are [Mermaid](https://mermaid.js.org) and render on GitHub; in VS Code install the
"Markdown Preview Mermaid Support" extension.

**Legend:** solid boxes are in v0.1. Dashed boxes are planned; the version is in the label.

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
    class banks,cards,payment,fxsrc,receipts,web planned
```

## 2. Hexagonal structure

```mermaid
flowchart TB
    subgraph driving["Driving adapters"]
        cli["CLI (typer)<br/>init · import · batches · show · blueprints"]
        web["Web UI (FastAPI, 127.0.0.1)<br/>v0.3"]
    end

    subgraph app["Application"]
        importsvc["ImportService<br/>inbox → detect → parse → save → process → archive"]
        registry["ParserRegistry<br/>picks a parser per file"]
        processors["Processors<br/>dedupe · transfers v0.4 · categories v0.4 · receipts v0.5"]
        reports["ReportService<br/>positions · net worth · spending"]
    end

    subgraph core["Domain: no I/O, no frameworks"]
        domain["Canonical model<br/>Money · Source · Account · Transaction<br/>BalanceSnapshot · PositionSnapshot · ImportBatch · Blueprint"]
        ports{{"Ports (typing.Protocol)<br/>FileStore · BlueprintStore · Parser<br/>LedgerRepository · AccountResolver · FxRates"}}
    end

    subgraph driven["Driven adapters"]
        fs["Filesystem store<br/>inbox · archive"]
        bpstore["TOML blueprint store<br/>built-in + private/blueprints"]
        interp["Blueprint interpreters<br/>delimited · xml"]
        camt["camt.053 parser<br/>v0.2"]
        sqlite["SQLite repository"]
        cfg["Config loader<br/>famfin.toml + category files"]
    end

    cli --> importsvc
    cli --> reports
    web -.-> reports
    importsvc --> registry
    importsvc --> processors
    app -->|"uses model and ports"| core
    driven -->|implements| ports

    classDef planned stroke-dasharray: 5 5
    class web,camt planned
```

## 3. Import flow: `famfin import`

```mermaid
sequenceDiagram
    actor Owner
    participant CLI as famfin CLI
    participant Svc as ImportService
    participant FS as FileStore
    participant Reg as ParserRegistry
    participant P as Parser
    participant Repo as LedgerRepository
    participant Proc as Processors

    Owner->>FS: save downloaded export in inbox/
    Owner->>CLI: famfin import
    CLI->>Svc: import_inbox()
    Svc->>FS: list_inbox()
    loop each file
        Svc->>Repo: already imported? (sha256, blueprint, version)
        Svc->>Reg: detect(file)
        alt a blueprint matches
            Reg-->>Svc: parser for id@version
            Svc->>P: parse(file, account resolver)
            P-->>Svc: ParseResult (records, warnings)
            Svc->>Repo: save batch and records in one transaction
            Svc->>Proc: process(batch)
            Svc->>FS: archive(file)
        else no match or validation failed
            Reg-->>Svc: reason
            Note over Svc,FS: file stays in inbox
        end
    end
    CLI-->>Owner: summary: counts, warnings, unmatched files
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
    parse --> validate["Validate<br/>required fields · balance continuity"]
    validate --> store[("Ledger<br/>SQLite")]
    store --> dedupe["Deduplicate<br/>fingerprint + occurrence"]
    dedupe --> transfers["Match transfers<br/>v0.4"]
    transfers --> categorize["Categorize by rules<br/>v0.4"]
    categorize --> receipts["Match receipts<br/>v0.5"]
    store --> report["ReportService<br/>FX at report time"]
    report --> ui["Web UI · v0.3<br/>positions · net worth · spending · house expenses"]

    classDef planned stroke-dasharray: 5 5
    class transfers,categorize,receipts,ui planned
```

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
- agent deny rules block the famfin home; agents push only through `scripts/agent_pr.sh`, gated by
  the pre-PR hook;
- gitleaks and GitHub push protection guard against accidental secrets.

## 7. Class model

### 7a. Domain model

```mermaid
classDiagram
    direction TB
    class Source {
        +id: str
        +name: str
        +category: SourceCategory
        +country: str
        +blueprints: list~str~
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
        +alias: str
        +owner: str
        +currency: str
        +match: str
    }
    class Blueprint {
        +id: str
        +version: int
        +kind: BlueprintKind
        +source_id: Optional~str~
        +produces: list~str~
        +status: str
    }
    class ImportBatch {
        +id: str
        +file_sha256: str
        +imported_at: datetime
        +counts: dict
        +warnings: list~str~
    }
    class Transaction {
        +id: str
        +booking_date: date
        +value_date: Optional~date~
        +amount: Money
        +original_amount: Optional~Money~
        +description: str
        +counterparty: str
        +fingerprint: str
    }
    class BalanceSnapshot {
        +as_of: date
        +balance: Money
    }
    class PositionSnapshot {
        +as_of: date
        +quantity: Decimal
        +price: Money
        +market_value: Money
        +cost_basis: Optional~Money~
    }
    class Instrument {
        +symbol: str
        +isin: Optional~str~
        +asset_class: str
        +currency: str
    }
    class Money {
        <<value object>>
        +amount: Decimal
        +currency: str
    }
    class Category {
        +id: str
        +name: str
        +parent_id: Optional~str~
    }
    class Transfer {
        +id: str
        +outgoing: Transaction
        +incoming: Transaction
    }
    class Receipt {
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
    PositionSnapshot "*" --> "1" Instrument
    ImportBatch "*" --> "1" Blueprint : read with
    ImportBatch "1" --> "*" Transaction : created
    Transaction "*" --> "0..1" Category
    Transfer "1" --> "2" Transaction
    Receipt "*" --> "0..1" Transaction
    Transaction ..> Money
```

### 7b. Import pipeline

```mermaid
classDiagram
    direction TB
    class ImportService {
        +import_inbox() list~ImportBatch~
        +import_file(path, blueprint) ImportBatch
    }
    class FileStore {
        <<port>>
        +list_inbox() list~Path~
        +archive(path, batch) Path
    }
    class BlueprintStore {
        <<port>>
        +load_all() list~Blueprint~
    }
    class ParserRegistry {
        +detect(path) Parser
        +get(blueprint_id, version) Parser
    }
    class Parser {
        <<interface>>
        +id: str
        +version: int
        +matches(path) bool
        +parse(path, accounts: AccountResolver) ParseResult
    }
    class DelimitedInterpreter {
        +blueprint: Blueprint
    }
    class XmlInterpreter {
        +blueprint: Blueprint
    }
    class Camt053Parser
    class ParseResult {
        +transactions: list~Transaction~
        +balances: list~BalanceSnapshot~
        +positions: list~PositionSnapshot~
        +warnings: list~str~
    }
    class AccountResolver {
        <<port>>
        +resolve(source_id, identifier) Account
    }
    class Processor {
        <<interface>>
        +process(batch, repository)
    }
    class Deduplicator
    class TransferMatcher
    class RuleCategorizer
    class ReceiptMatcher
    class LedgerRepository {
        <<port>>
        +save(batch, result)
        +transactions(query) list~Transaction~
        +snapshots(query) list
    }
    class BlueprintTester {
        +test(blueprint, sample) ParseResult
        +approve(blueprint, sample) Path
    }
    class FxRates {
        <<port>>
        +rate(on: date, source: str, target: str) Decimal
    }
    class ReportService {
        +positions(on: date)
        +net_worth(period, currency)
        +spending_by_category(period)
    }
    class WebApp {
        FastAPI on 127.0.0.1
    }
    ImportService --> FileStore
    ImportService --> ParserRegistry
    ImportService --> LedgerRepository
    ImportService --> "*" Processor : runs in order
    ParserRegistry --> BlueprintStore
    ParserRegistry o-- "*" Parser
    Parser <|.. DelimitedInterpreter
    Parser <|.. XmlInterpreter
    Parser <|.. Camt053Parser
    Parser ..> ParseResult : returns
    Parser ..> AccountResolver
    Processor <|.. Deduplicator
    Processor <|.. TransferMatcher
    Processor <|.. RuleCategorizer
    Processor <|.. ReceiptMatcher
    BlueprintTester --> ParserRegistry
    WebApp --> ReportService
    ReportService --> LedgerRepository
    ReportService --> FxRates
```

- **Interpreters** are the only parsing code per file kind; everything source-specific is in a
  blueprint. `Camt053Parser` is code because camt.053 is an ISO standard shared by many banks.
- **Processors** run after every import, in order, each idempotent.
- **BlueprintTester** backs `famfin blueprints test` and `approve`.
