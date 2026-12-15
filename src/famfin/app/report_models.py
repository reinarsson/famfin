from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from famfin.domain.model import AssetClass
from famfin.domain.money import Money

# Also the maximum age of an FX rate before a warning; see docs/SPEC.md "Currency conversion".
STALE_AFTER_DAYS = 7


class HoldingType(enum.StrEnum):
    INVESTMENTS = "investments"
    CASH = "cash"


# Source id of an amount whose account is known to neither the ledger nor the configuration. Empty
# so it cannot collide with a configured source id.
UNKNOWN_SOURCE = ""
UNKNOWN_SOURCE_NAME = "unknown source"


class UnknownSourceError(LookupError):
    """The requested source is neither configured nor known to the ledger."""


#: Row label of an account valuation in the investments view; see docs/SPEC.md "Views".
ACCOUNT_VALUE_LABEL = "account value"


# Allocation bucket of account valuations, which have no asset class; see docs/SPEC.md "Views".
class AllocationBucket(enum.StrEnum):
    ACCOUNT_VALUATION = "account valuation"


class HoldingKind(enum.StrEnum):
    POSITION = "position"
    VALUATION = "valuation"


# base is None exactly when no rate was found; such amounts are never added to totals.
@dataclass(frozen=True, kw_only=True)
class Converted:
    native: Money
    rate: Decimal | None
    rate_as_of: date | None
    base: Money | None


@dataclass(frozen=True, kw_only=True)
class SourceTab:
    id: str
    name: str


@dataclass(frozen=True, kw_only=True)
class HoldingRow:
    account_alias: str
    source_id: str
    source_name: str
    owner: str
    symbol: str
    isin: str | None
    asset_class: AssetClass | None
    as_of: date
    # None for an account valuation, which has no instruments; see docs/SPEC.md "Views".
    quantity: Decimal | None
    price: Money | None
    # For a valuation row, native is the account's total value and base the invested value
    # (total less cash), and cost is likewise cost less cash.
    value: Converted
    cost: Converted | None
    gain: Money | None
    gain_pct: Decimal | None
    share: Decimal | None
    # Set only in a member view, for a joint account: the fraction of the account counted.
    account_share: Decimal | None = None
    kind: HoldingKind = HoldingKind.POSITION

    @property
    def is_valuation(self) -> bool:
        return self.kind is HoldingKind.VALUATION


@dataclass(frozen=True, kw_only=True)
class Holdings:
    rows: list[HoldingRow]
    by_asset_class: dict[AssetClass | AllocationBucket, Money]
    by_currency: dict[str, Money]
    total: Money
    complete: bool
    warnings: list[str]
    data_as_of: date | None
    stale_accounts: list[str]
    # Sources with a holding row in the member view (not narrowed by the source filter), by name.
    tabs: list[SourceTab]


@dataclass(frozen=True, kw_only=True)
class CashRow:
    account_alias: str
    owner: str
    currency: str
    balance: Converted
    as_of: date
    last_import: datetime | None
    account_share: Decimal | None = None


@dataclass(frozen=True, kw_only=True)
class CashView:
    rows: list[CashRow]
    total: Money
    complete: bool
    warnings: list[str]
    data_as_of: date | None
    stale_accounts: list[str]


@dataclass(frozen=True, kw_only=True)
class NetWorth:
    total: Money
    by_owner: dict[str, Money]
    by_type: dict[HoldingType, Money]
    # Keyed by native currency, valued in the base currency.
    by_currency: dict[str, Money]
    complete: bool
    warnings: list[str]
    data_as_of: date | None
    stale_accounts: list[str]
    not_included: list[str]


@dataclass(frozen=True, kw_only=True)
class NetWorthPoint:
    as_of: date
    total: Money
    complete: bool
