"""Canonical domain model: sources, accounts, transactions, snapshots, batches."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from famfin.domain.money import Money


class SourceCategory(enum.StrEnum):
    """Category of a financial source."""

    BANK = "bank"
    CARD = "card"
    PAYMENT_ACCOUNT = "payment_account"
    BROKER = "broker"
    RECEIPTS = "receipts"
    REFERENCE_DATA = "reference_data"


class AssetClass(enum.StrEnum):
    """Asset class of a financial instrument."""

    STOCK = "STK"
    BOND = "BOND"
    OPTION = "OPT"
    FUTURE = "FUT"
    FOREX = "FX"
    FUND = "FUND"
    CRYPTO = "CRYPTO"
    CASH = "CASH"
    OTHER = "OTHER"


@dataclass(frozen=True)
class Source:
    """A financial institution or data provider.

    Args:
        id: Owner-chosen identifier, e.g. "zkb" or "ibkr".
        name: Human-readable name.
        category: Broad category of this source.
        country: ISO 3166-1 alpha-2 country code.
        blueprints: Format ids this source exports in.
    """

    id: str
    name: str
    category: SourceCategory
    country: str
    blueprints: tuple[str, ...]


@dataclass(frozen=True)
class Account:
    """A single account at a source.

    Args:
        id: Stable identifier (source_id + alias slug).
        source_id: Id of the parent Source.
        alias: Human-readable label chosen by the owner.
        owner: Household member id.
        currency: ISO 4217 primary currency.
        kind: Free-form account type, e.g. "checking", "brokerage".
    """

    id: str
    source_id: str
    alias: str
    owner: str
    currency: str
    kind: str


@dataclass(frozen=True)
class Transaction:
    """A single debit or credit entry on an account.

    Args:
        id: Stable identifier derived from fingerprint.
        account_id: Id of the owning Account.
        booking_date: Date the transaction was booked.
        value_date: Value date (may equal booking_date).
        amount: Signed amount in the account currency.
        original_amount: Amount in the original currency, if converted.
        description: Narration from the export.
        counterparty: Payee or payer name, if known.
        reference: Payment reference or end-to-end id, if present.
        fingerprint: Deduplication key (account, date, amount, normalised description).
        category_id: Optional category assignment (v0.4+).
        transfer_id: Links the two legs of an internal transfer (v0.4+).
        batch_id: Id of the ImportBatch that created this record.
    """

    id: str
    account_id: str
    booking_date: date
    value_date: date
    amount: Money
    original_amount: Money | None
    description: str
    counterparty: str | None
    reference: str | None
    fingerprint: str
    category_id: str | None
    transfer_id: str | None
    batch_id: str


@dataclass(frozen=True)
class BalanceSnapshot:
    """End-of-day account balance.

    Identity: (account_id, as_of). A newer import replaces an older one.

    Args:
        account_id: Id of the owning Account.
        as_of: Date of this balance.
        balance: Balance in the account currency.
        batch_id: Id of the ImportBatch that created this record.
    """

    account_id: str
    as_of: date
    balance: Money
    batch_id: str


@dataclass(frozen=True)
class Instrument:
    """A tradeable financial instrument.

    Args:
        symbol: Ticker or exchange symbol.
        isin: ISIN code, if known.
        asset_class: Broad asset class.
        currency: Trading currency.
    """

    symbol: str
    isin: str | None
    asset_class: AssetClass
    currency: str


@dataclass(frozen=True)
class PositionSnapshot:
    """End-of-day holding of one instrument in one account.

    Identity: (account_id, as_of, instrument). A newer import replaces an older one.

    Args:
        account_id: Id of the owning Account.
        as_of: Date of this snapshot.
        instrument: The held instrument.
        quantity: Number of units held.
        price: Price per unit in the instrument currency.
        market_value: quantity x price, in the instrument currency.
        cost_basis: Total cost basis, if available.
        batch_id: Id of the ImportBatch that created this record.
    """

    account_id: str
    as_of: date
    instrument: Instrument
    quantity: Decimal
    price: Money
    market_value: Money
    cost_basis: Money | None
    batch_id: str


@dataclass(frozen=True)
class ImportBatch:
    """Record of a single file import.

    Identity: (file_sha256, blueprint_id, blueprint_version). Re-importing the same
    file with the same blueprint is a no-op.

    Args:
        id: Stable identifier (UUID).
        file_sha256: SHA-256 hex digest of the imported file.
        file_name: Original file name (no path, no account identifiers).
        blueprint_id: Id of the blueprint or parser used.
        blueprint_version: Version of the blueprint used.
        imported_at: UTC timestamp of import.
        counts: Row counts by record type, e.g. {"transactions": 42, "balances": 1}.
        warnings: Non-fatal warnings raised during import.
    """

    id: str
    file_sha256: str
    file_name: str
    blueprint_id: str
    blueprint_version: int
    imported_at: datetime
    counts: dict[str, int] = field(default_factory=dict)
    warnings: tuple[str, ...] = field(default_factory=tuple)
