from collections.abc import Iterator
from pathlib import Path

import bp_samples
import pytest
from bp_samples import write

from famfin.adapters.sqlite_repo import SqliteLedgerRepository


@pytest.fixture
def bdir(tmp_path: Path) -> Path:
    path = tmp_path / "blueprints"
    path.mkdir()
    return path


@pytest.fixture
def bank_bp(bdir: Path) -> Path:
    return write(bdir, "example-bank-csv@1.toml", bp_samples.BANK_TOML)


@pytest.fixture
def broker_bp(bdir: Path) -> Path:
    return write(bdir, "example-broker-xml@1.toml", bp_samples.BROKER_TOML)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "data" / "famfin.db"


@pytest.fixture
def repo(db: Path) -> Iterator[SqliteLedgerRepository]:
    ledger = SqliteLedgerRepository(db)
    yield ledger
    ledger.close()
