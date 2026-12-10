"""Shared fictional records and helpers for the ledger store tests."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from famfin.domain.model import (
    Account,
    AssetClass,
    BalanceSnapshot,
    ImportBatch,
    Instrument,
    PositionSnapshot,
    Transaction,
)
from famfin.domain.money import Money

ACCOUNT = Account("demo-main", "demo", "Main", "ann", "CHF", "bank")
DAY = date(2025, 1, 31)


def batch(n: int = 1, sha: str = "a" * 64, version: int = 1) -> ImportBatch:
    return ImportBatch(
        id=f"b{n}",
        file_sha256=sha,
        file_name=f"file{n}.csv",
        blueprint_id="demo-csv",
        blueprint_version=version,
        imported_at=datetime(2025, 2, n, 12, 0, tzinfo=UTC),
        counts={"positions": 1},
        warnings=("careful",),
    )


def txn(fp: str, batch_id: str = "b1", amount: str = "-12.30") -> Transaction:
    return Transaction(
        id=f"t-{fp}",
        account_id=ACCOUNT.id,
        booking_date=DAY,
        value_date=DAY,
        amount=Money(Decimal(amount), "CHF"),
        original_amount=Money(Decimal("10.1"), "EUR"),
        description="Coffee",
        counterparty=None,
        reference=None,
        fingerprint=fp,
        category_id=None,
        transfer_id=None,
        batch_id=batch_id,
    )


def pos(qty: str, batch_id: str = "b1", day: date = DAY, symbol: str = "ABC") -> PositionSnapshot:
    return PositionSnapshot(
        account_id=ACCOUNT.id,
        as_of=day,
        instrument=Instrument(symbol, "XX0000000000", AssetClass.STOCK, "USD"),
        quantity=Decimal(qty),
        price=Money(Decimal("1.123456789"), "USD"),
        market_value=Money(Decimal("5.5"), "USD"),
        cost_basis=Money(Decimal("4"), "USD"),
        batch_id=batch_id,
    )


def bal(amount: str, batch_id: str = "b1") -> BalanceSnapshot:
    return BalanceSnapshot(ACCOUNT.id, DAY, Money(Decimal(amount), "CHF"), batch_id)


def stored_fingerprints(db: Path) -> set[str]:
    with closing(sqlite3.connect(db)) as conn:
        return {r[0] for r in conn.execute("SELECT fingerprint FROM transactions")}
