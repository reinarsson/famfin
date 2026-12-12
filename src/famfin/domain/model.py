from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from famfin.domain.money import Money


class SourceCategory(enum.StrEnum):
    BANK = "bank"
    CARD = "card"
    PAYMENT_ACCOUNT = "payment_account"
    BROKER = "broker"
    RECEIPTS = "receipts"
    REFERENCE_DATA = "reference_data"


class AssetClass(enum.StrEnum):
    STOCK = "STK"
    BOND = "BOND"
    OPTION = "OPT"
    FUTURE = "FUT"
    FOREX = "FX"
    FUND = "FUND"
    CRYPTO = "CRYPTO"
    CASH = "CASH"
    OTHER = "OTHER"


class SnapshotKind(enum.StrEnum):
    POSITIONS = "positions"
    BALANCES = "balances"
    VALUATIONS = "valuations"


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    category: SourceCategory
    country: str
    blueprints: tuple[str, ...]


# Owner value of an account shared by the household; see docs/SPEC.md "Configuration".
JOINT_OWNER = "joint"
DEFAULT_JOINT_SHARE = Decimal("0.5")


# The one place the default is applied: the loader stores the result on Account.share, and reports
# call it again so a joint account known only to the ledger (share None) also counts at the default.
def joint_share(share: Decimal | None) -> Decimal:
    return DEFAULT_JOINT_SHARE if share is None else share


# share is configuration, never stored in the ledger: it is None for ledger-loaded accounts and
# for non-joint accounts. A joint account without a share counts at DEFAULT_JOINT_SHARE.
@dataclass(frozen=True)
class Account:
    id: str
    source_id: str
    alias: str
    owner: str
    currency: str
    kind: str
    share: Decimal | None = None


@dataclass(frozen=True)
class Transaction:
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


# Unique per (account, as_of, currency); a newer import replaces the whole (account, as_of)
# snapshot. See docs/SPEC.md "Identity rules".
@dataclass(frozen=True)
class BalanceSnapshot:
    account_id: str
    as_of: date
    balance: Money
    batch_id: str


@dataclass(frozen=True)
class Instrument:
    symbol: str
    isin: str | None
    asset_class: AssetClass
    currency: str


# A broker without per-instrument positions reports one total per account and date; unique per
# (account, as_of), replaced as a whole snapshot. See docs/SPEC.md "Identity rules".
@dataclass(frozen=True)
class AccountValuation:
    account_id: str
    as_of: date
    total_value: Money
    cost: Money | None
    batch_id: str


# An import covered (account, kind, as_of), even with no rows: a sold-out account has an empty
# positions snapshot. See docs/SPEC.md "Identity rules".
@dataclass(frozen=True)
class SnapshotCoverage:
    account_id: str
    kind: SnapshotKind
    as_of: date
    batch_id: str


# Unique per (account, as_of, instrument incl. ISIN); replaced as a whole snapshot like balances.
# See docs/SPEC.md "Identity rules".
@dataclass(frozen=True)
class PositionSnapshot:
    account_id: str
    as_of: date
    instrument: Instrument
    quantity: Decimal
    price: Money
    market_value: Money
    cost_basis: Money | None
    batch_id: str


# Unique per (as_of, from_currency, to_currency), not tied to an account: 1 from = rate to.
# See docs/SPEC.md "Identity rules".
@dataclass(frozen=True)
class FxRate:
    as_of: date
    from_currency: str
    to_currency: str
    rate: Decimal
    batch_id: str


# `as_of` is the date of the rate used, so reports can warn on old rates; see docs/SPEC.md
# "Currency conversion".
@dataclass(frozen=True)
class FxQuote:
    rate: Decimal
    as_of: date


@dataclass(frozen=True)
class ImportBatch:
    id: str
    file_sha256: str
    file_name: str
    blueprint_id: str
    blueprint_version: int
    imported_at: datetime
    counts: dict[str, int] = field(default_factory=dict)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    # Inclusive first and last day the export covers, when the blueprint declares a [period].
    period: tuple[date, date] | None = None
