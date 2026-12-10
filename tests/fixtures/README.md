# tests/fixtures

Fixtures for the import engine's own tests: fictional data that exercises the engine logic
(delimited and XML parsing, deduplication, account resolution, blueprint validation).

These fixtures are built directly in tests or committed here as generic fictional examples that
contain no real institution names, account numbers or financial data.

**Real-format fixtures** (sanitized samples and approved expected.json for specific blueprints)
live in `private/fixtures/<format-id>/<version>/`, which is gitignored. Golden tests that read
those fixtures skip automatically when `private/` is absent (e.g. in CI).
