# Source descriptors

A *source* is anything the household gets financial data from: a bank, a card provider, a payment
account, a broker, a receipt store, or reference data such as FX rates. Each source in use is
described by one descriptor in `private/docs/sources/<id>.md`, which never leaves the machine. This
file defines the format and names no real institution.

A descriptor answers three questions for whoever writes or reviews a blueprint:

1. **Who:** the institution, its website and the regulatory context.
2. **How to get the file:** where in the portal or app the export is, which options to pick, and
   how often to download.
3. **What the file looks like:** format, structure and quirks, and which blueprint reads it.

## Fields

| Field | What to write |
|---|---|
| **id** | The source id used in the config files and in archive folder names |
| **Category** | `bank`, `card`, `payment-account`, `broker`, `receipts` or `reference-data` |
| **Institution** | Brand or legal name |
| **Web address** | Public website and the portal or app where exports are downloaded |
| **Country and regulation** | Jurisdiction; relevant only as background |
| **Export location** | Menu path in the portal or app |
| **Export options** | Settings to choose: format, period, sections, language, encoding |
| **Download cadence** | How often, and what period each file should cover so files overlap slightly |
| **File format** | `csv`, `xml`, `camt.053`, `pdf`, `json`; encoding, delimiter, decimal and thousands separators, date format, sign convention |
| **Data provided** | Which of: transactions, balances, positions, card statements, receipts, rates |
| **Account identification** | How a file shows which account it belongs to (column, header line, attribute) |
| **Currencies** | Currencies the source reports in; foreign-currency amounts and FX fees |
| **History depth** | How far back an export can go |
| **Quirks** | Pending vs booked, reversals, fees on separate lines, duplicate rows across exports, language-dependent headers |
| **Blueprint** | `<format-id>@<version>` and status, or the standard-format parser used |
| **Fixture** | `private/fixtures/<format-id>/<version>/` |
| **Accounts** | Aliases and owners only. Never account numbers, IBANs or balances |
| **Roadmap** | Version in which this source is planned |
| **Verified** | Date the export steps and format were last checked against a real download |

## Template

Copy into `private/docs/sources/<id>.md`. Write `TBD` rather than guessing.

```markdown
# <Institution>: source descriptor

| Field | Value |
|---|---|
| id | `<id>` |
| Category | |
| Institution | |
| Web address | |
| Country and regulation | |
| Export location | |
| Export options | |
| Download cadence | |
| File format | |
| Data provided | |
| Account identification | |
| Currencies | |
| History depth | |
| Quirks | |
| Blueprint | `<format-id>@1` · draft |
| Fixture | `private/fixtures/<format-id>/1/` |
| Accounts | |
| Roadmap | v0.x |
| Verified | |

## Config entry

    [<id>]
    name = "<Institution>"
    country = "<CC>"
    blueprints = ["<format-id>"]

    [[<id>.accounts]]
    alias = "<alias>"
    owner = "me"
    currency = "CHF"
    match = "<identifier suffix>"

## Notes

Anything a blueprint author needs beyond the table.
```
