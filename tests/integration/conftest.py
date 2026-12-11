from collections.abc import Iterator
from pathlib import Path

import bp_samples
import pytest
from bp_samples import write
from import_helpers import BANKS_TOML, FAMFIN_TOML, INVEST_TOML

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


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "home"
    bdir = tmp_path / "blueprints"
    bdir.mkdir()
    write(bdir, "example-bank-csv@1.toml", bp_samples.BANK_TOML)
    write(bdir, "example-broker-xml@1.toml", bp_samples.BROKER_TOML)
    for name in ("config", "inbox", "archive", "data"):
        (root / name).mkdir(parents=True)
    config = root / "config"
    (config / "famfin.toml").write_text(
        FAMFIN_TOML.replace("BDIR", bdir.as_posix()), encoding="utf-8"
    )
    (config / "banks.toml").write_text(BANKS_TOML, encoding="utf-8")
    (config / "investments.toml").write_text(INVEST_TOML, encoding="utf-8")
    monkeypatch.setenv("FAMFIN_HOME", str(root))
    return root
