# famfin

A local-first household finance dashboard that imports manually downloaded export files from banks,
card providers, payment accounts and brokers using versioned blueprints into one canonical model
stored in SQLite, and shows them on a local web page. famfin holds no credentials and makes no
calls to any institution; financial data never leaves your machine. See [docs/SPEC.md](docs/SPEC.md)
for the full specification.
