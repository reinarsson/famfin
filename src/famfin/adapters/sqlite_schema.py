from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

SCHEMA_VERSION = 3


# Stored as TEXT for an exact Decimal round trip; floats are rejected. See docs/SPEC.md "Storage".
class DecimalText(TypeDecorator[Decimal]):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        if not isinstance(value, Decimal):
            raise TypeError(f"DecimalText accepts Decimal only, not {type(value).__name__}")
        return str(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        return None if value is None else Decimal(value)


metadata = MetaData()

batches = Table(
    "batches",
    metadata,
    Column("id", Text, primary_key=True),
    Column("file_sha256", Text, nullable=False),
    Column("file_name", Text, nullable=False),
    Column("blueprint_id", Text, nullable=False),
    Column("blueprint_version", Integer, nullable=False),
    Column("imported_at", Text, nullable=False),
    Column("counts", Text, nullable=False),
    Column("warnings", Text, nullable=False),
    Column("period_start", Text),
    Column("period_end", Text),
    UniqueConstraint("file_sha256", "blueprint_id", "blueprint_version"),
)

accounts = Table(
    "accounts",
    metadata,
    Column("id", Text, primary_key=True),
    Column("source_id", Text, nullable=False),
    Column("alias", Text, nullable=False),
    Column("owner", Text, nullable=False),
    Column("currency", Text, nullable=False),
    Column("kind", Text, nullable=False),
)

transactions = Table(
    "transactions",
    metadata,
    Column("id", Text, primary_key=True),
    Column("account_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("booking_date", Text, nullable=False),
    Column("value_date", Text, nullable=False),
    Column("amount", DecimalText, nullable=False),
    Column("currency", Text, nullable=False),
    Column("original_amount", DecimalText),
    Column("original_currency", Text),
    Column("description", Text, nullable=False),
    Column("counterparty", Text),
    Column("reference", Text),
    Column("fingerprint", Text, nullable=False, unique=True),
    Column("category_id", Text),
    Column("transfer_id", Text),
    Column("batch_id", Text, ForeignKey("batches.id"), nullable=False),
)

balances = Table(
    "balances",
    metadata,
    Column("account_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("as_of", Text, nullable=False),
    Column("currency", Text, nullable=False),
    Column("amount", DecimalText, nullable=False),
    Column("batch_id", Text, ForeignKey("batches.id"), nullable=False),
    PrimaryKeyConstraint("account_id", "as_of", "currency"),
)

positions = Table(
    "positions",
    metadata,
    Column("account_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("as_of", Text, nullable=False),
    Column("symbol", Text, nullable=False),
    Column("currency", Text, nullable=False),
    Column("isin", Text),
    Column("asset_class", Text, nullable=False),
    Column("quantity", DecimalText, nullable=False),
    Column("price", DecimalText, nullable=False),
    Column("price_currency", Text, nullable=False),
    Column("market_value", DecimalText, nullable=False),
    Column("market_value_currency", Text, nullable=False),
    Column("cost_basis", DecimalText),
    Column("cost_basis_currency", Text),
    Column("batch_id", Text, ForeignKey("batches.id"), nullable=False),
    Column("isin_key", Text, nullable=False),
    PrimaryKeyConstraint("account_id", "as_of", "symbol", "currency", "isin_key"),
)

valuations = Table(
    "valuations",
    metadata,
    Column("account_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("as_of", Text, nullable=False),
    Column("total_value", DecimalText, nullable=False),
    Column("currency", Text, nullable=False),
    Column("cost", DecimalText),
    Column("cost_currency", Text),
    Column("batch_id", Text, ForeignKey("batches.id"), nullable=False),
    PrimaryKeyConstraint("account_id", "as_of"),
)

snapshot_coverage = Table(
    "snapshot_coverage",
    metadata,
    Column("account_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("kind", Text, nullable=False),
    Column("as_of", Text, nullable=False),
    Column("batch_id", Text, ForeignKey("batches.id"), nullable=False),
    PrimaryKeyConstraint("account_id", "kind", "as_of"),
)

fx_rates = Table(
    "fx_rates",
    metadata,
    Column("as_of", Text, nullable=False),
    Column("from_currency", Text, nullable=False),
    Column("to_currency", Text, nullable=False),
    Column("rate", DecimalText, nullable=False),
    Column("batch_id", Text, ForeignKey("batches.id"), nullable=False),
    PrimaryKeyConstraint("as_of", "from_currency", "to_currency"),
)
