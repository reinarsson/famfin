# Security

## Design

famfin stores no credentials. The owner logs in to each institution and downloads export files
manually. famfin makes no network calls to any institution or external service.

Real exports and the database live only in the famfin home directory (`FAMFIN_HOME` or the
platform data directory), which is never inside a git working tree.

`private/` is a local-only git repository with no remote. It holds only sanitized samples,
blueprints and descriptors — no real account numbers, IBANs, balances or transactions.

Agents see code, blueprints and sanitized samples only. Deny rules and hooks provide a second
line of defence against agents reading the famfin home or staging private/ files.

## Reporting a vulnerability

Open an issue in this repository. For sensitive findings, email the repository owner directly.
Please do not post real financial data in issues or pull requests.
