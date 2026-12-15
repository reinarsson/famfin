from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal

from famfin.app.report_models import (
    STALE_AFTER_DAYS,
    UNKNOWN_SOURCE,
    UNKNOWN_SOURCE_NAME,
    AllocationBucket,
    CashRow,
    CashView,
    Converted,
    HoldingKind,
    HoldingRow,
    Holdings,
    HoldingType,
    NetWorth,
    NetWorthPoint,
    SourceTab,
    UnknownSourceError,
)
from famfin.domain.model import (
    JOINT_OWNER,
    Account,
    AccountValuation,
    AssetClass,
    BalanceSnapshot,
    PositionSnapshot,
    SnapshotCoverage,
    SnapshotKind,
    joint_share,
)
from famfin.domain.money import Money
from famfin.ports import Clock, FxRates, LedgerRepository

# Owner label for amounts whose account is not known to the ledger or the configuration.
UNKNOWN_OWNER = "unknown"


_FULL = Decimal(1)


@dataclass
class _Collector:
    warnings: list[str]
    complete: bool = True

    def add_warning(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)


@dataclass
class _Totals:
    collector: _Collector = field(default_factory=lambda: _Collector(warnings=[]))
    by_owner: dict[str, list[Money]] = field(default_factory=lambda: defaultdict(list))
    by_type: dict[HoldingType, list[Money]] = field(default_factory=lambda: defaultdict(list))
    by_currency: dict[str, list[Money]] = field(default_factory=lambda: defaultdict(list))


# The one place base-minus-cash is computed: invested value and invested cost.
def _less_cash(amount: Money | None, cash: Money | None) -> Money | None:
    if amount is None or cash is None:
        return None
    return Money(amount.amount - cash.amount, amount.currency)


# One account valuation in base currency, with the cash of the same date and rate; cash is None
# when a balance has no rate.
@dataclass(frozen=True)
class _ValuationSplit:
    valuation: AccountValuation
    weight: Decimal
    total: Converted
    cash: Money | None

    @property
    def invested(self) -> Money | None:
        return _less_cash(self.total.base, self.cash)


class ReportService:
    def __init__(
        self,
        ledger: LedgerRepository,
        fx: FxRates,
        base_currency: str,
        clock: Clock,
        accounts: list[Account] | None = None,
        source_names: Mapping[str, str] | None = None,
    ) -> None:
        self._ledger = ledger
        self._fx = fx
        self._base_currency = base_currency
        self._clock = clock
        self._configured = accounts
        self._source_names = dict(source_names or {})

    # Valuation date is the snapshot's own as_of, so a stale account is valued at its last known
    # rate rather than today's; see docs/SPEC.md "Currency conversion".
    def _convert(
        self, native: Money, as_of: date, collector: _Collector, *, in_total: bool = True
    ) -> Converted:
        base = self._base_currency
        quote = self._fx.rate(native.currency, base, as_of)
        pair = f"{native.currency}/{base}"
        if quote is None:
            collector.complete = collector.complete and not in_total
            collector.add_warning(f"no FX rate {pair} on or before {as_of}; value not included")
            return Converted(native=native, rate=None, rate_as_of=None, base=None)
        if (as_of - quote.as_of).days > STALE_AFTER_DAYS:
            collector.add_warning(f"FX rate {pair} is from {quote.as_of}, old for {as_of}")
        return Converted(
            native=native,
            rate=quote.rate,
            rate_as_of=quote.as_of,
            base=Money(native.amount * quote.rate, base),
        )

    def _account_lookup(self) -> dict[str, Account]:
        known = {a.id: a for a in self._ledger.accounts()}
        known.update({a.id: a for a in self._configured or []})
        return known

    # Fraction of an account counted in a view; None when the account is not in it. The household
    # view (member None) counts every account once at 100%, known or not. See docs/SPEC.md "Views".
    @staticmethod
    def _weight(account: Account | None, member: str | None) -> Decimal | None:
        if member is None:
            return _FULL
        if account is None:
            return None
        if account.owner == member:
            return _FULL
        if account.owner == JOINT_OWNER:
            return joint_share(account.share)
        return None

    # An account with a valuation on or before the date is valued by it alone: its positions are
    # ignored and its balance is part of the valuation; see docs/SPEC.md "Views".
    def _scoped_valuations(
        self, day: date, accounts: dict[str, Account], member: str | None
    ) -> list[tuple[AccountValuation, Decimal]]:
        scoped = []
        for valuation in self._ledger.get_valuations(as_of=day):
            weight = self._weight(accounts.get(valuation.account_id), member)
            if weight is not None:
                scoped.append((self._scale_valuation(valuation, weight), weight))
        return scoped

    def _scale_valuation(self, valuation: AccountValuation, weight: Decimal) -> AccountValuation:
        if weight == _FULL:
            return valuation
        return replace(
            valuation,
            total_value=self._scale(valuation.total_value, weight),
            cost=None if valuation.cost is None else self._scale(valuation.cost, weight),
        )

    # Cash is the account's latest balance on or before the valuation date, converted at that
    # date, so total and cash share one date and one rate; see docs/SPEC.md "Views".
    def _split_valuation(
        self, valuation: AccountValuation, weight: Decimal, collector: _Collector
    ) -> _ValuationSplit:
        total = self._convert(valuation.total_value, valuation.as_of, collector)
        balances = self._ledger.get_balances(as_of=valuation.as_of, account_id=valuation.account_id)
        parts = [
            self._convert(self._scale(b.balance, weight), valuation.as_of, collector)
            for b in balances
        ]
        if any(part.base is None for part in parts):
            return _ValuationSplit(valuation, weight, total, None)
        cash = sum((part.base.amount for part in parts if part.base is not None), Decimal(0))
        return _ValuationSplit(valuation, weight, total, Money(cash, self._base_currency))

    def _scoped_positions(
        self,
        day: date,
        accounts: dict[str, Account],
        member: str | None,
        valued: set[str] | None = None,
    ) -> list[tuple[PositionSnapshot, Decimal]]:
        scoped = []
        for position in self._ledger.get_positions(as_of=day):
            if position.account_id in (valued or set()):
                continue
            weight = self._weight(accounts.get(position.account_id), member)
            if weight is not None:
                scoped.append((self._scale_position(position, weight), weight))
        return scoped

    def _scoped_balances(
        self, day: date, accounts: dict[str, Account], member: str | None
    ) -> list[tuple[BalanceSnapshot, Decimal]]:
        scoped = []
        for balance in self._ledger.get_balances(as_of=day):
            weight = self._weight(accounts.get(balance.account_id), member)
            if weight is not None:
                scoped.append(
                    (replace(balance, balance=self._scale(balance.balance, weight)), weight)
                )
        return scoped

    def _scoped_coverage(
        self,
        coverage: list[SnapshotCoverage],
        accounts: dict[str, Account],
        member: str | None,
    ) -> list[SnapshotCoverage]:
        return [c for c in coverage if self._weight(accounts.get(c.account_id), member) is not None]

    @staticmethod
    def _scale(money: Money, weight: Decimal) -> Money:
        return money if weight == _FULL else Money(money.amount * weight, money.currency)

    def _scale_position(self, position: PositionSnapshot, weight: Decimal) -> PositionSnapshot:
        if weight == _FULL:
            return position
        return replace(
            position,
            quantity=position.quantity * weight,
            market_value=self._scale(position.market_value, weight),
            cost_basis=None
            if position.cost_basis is None
            else self._scale(position.cost_basis, weight),
        )

    @staticmethod
    def _account_share(
        account: Account | None, weight: Decimal, member: str | None
    ) -> Decimal | None:
        if member is None or account is None or account.owner != JOINT_OWNER:
            return None
        return weight

    def _resolve_date(self, as_of: date | None) -> date:
        return self._clock.today() if as_of is None else as_of

    def _sum(self, values: list[Money]) -> Money:
        return Money(sum((v.amount for v in values), Decimal(0)), self._base_currency)

    # Staleness is measured against the date shown, so historical reports are not all stale.
    @staticmethod
    def _stale_aliases(
        coverage: list[SnapshotCoverage], accounts: dict[str, Account], day: date
    ) -> list[str]:
        stale = {c.account_id for c in coverage if (day - c.as_of).days > STALE_AFTER_DAYS}
        return sorted(accounts[a].alias if a in accounts else a for a in stale)

    def _book(
        self,
        totals: _Totals,
        account: Account | None,
        kind: HoldingType,
        native: Money,
        snapshot_date: date,
    ) -> None:
        converted = self._convert(native, snapshot_date, totals.collector)
        if converted.base is None:
            return
        totals.by_owner[account.owner if account else UNKNOWN_OWNER].append(converted.base)
        totals.by_type[kind].append(converted.base)
        totals.by_currency[native.currency].append(converted.base)

    # Counts total_value only; its balance is split out as cash, the rest is investments. A missing
    # rate for either part excludes the whole account, never a rate of 1.
    def _book_valuation(
        self, totals: _Totals, account: Account | None, split: _ValuationSplit
    ) -> None:
        invested = split.invested
        if split.total.base is None or split.cash is None or invested is None:
            return
        totals.by_owner[account.owner if account else UNKNOWN_OWNER].append(split.total.base)
        totals.by_type[HoldingType.CASH].append(split.cash)
        totals.by_type[HoldingType.INVESTMENTS].append(invested)
        totals.by_currency[split.valuation.total_value.currency].append(split.total.base)

    def net_worth(self, as_of: date | None = None, member: str | None = None) -> NetWorth:
        day = self._resolve_date(as_of)
        accounts = self._account_lookup()
        totals = _Totals()
        valuations = self._scoped_valuations(day, accounts, member)
        valued = {v.account_id for v, _ in valuations}
        balances = self._scoped_balances(day, accounts, member)
        for valuation, weight in valuations:
            split = self._split_valuation(valuation, weight, totals.collector)
            self._book_valuation(totals, accounts.get(valuation.account_id), split)
        for position, _ in self._scoped_positions(day, accounts, member, valued):
            account = accounts.get(position.account_id)
            self._book(
                totals, account, HoldingType.INVESTMENTS, position.market_value, position.as_of
            )
        for balance, _ in balances:
            if balance.account_id in valued:
                continue
            account = accounts.get(balance.account_id)
            self._book(totals, account, HoldingType.CASH, balance.balance, balance.as_of)
        all_coverage = self._ledger.get_coverage(as_of=day)
        coverage = self._dating_coverage(
            self._scoped_coverage(all_coverage, accounts, member), valued
        )
        covered = {c.account_id for c in all_coverage}
        # Configured accounts in the view with no snapshot on or before the date shown.
        not_included = sorted(
            a.alias
            for a in self._configured or []
            if a.id not in covered and self._weight(a, member) is not None
        )
        all_values = [m for values in totals.by_type.values() for m in values]
        return NetWorth(
            total=self._sum(all_values),
            by_owner={}
            if member is not None
            else {k: self._sum(v) for k, v in sorted(totals.by_owner.items())},
            by_type={kind: self._sum(totals.by_type.get(kind, [])) for kind in HoldingType},
            by_currency={k: self._sum(v) for k, v in sorted(totals.by_currency.items())},
            complete=totals.collector.complete,
            warnings=totals.collector.warnings,
            data_as_of=max((c.as_of for c in coverage), default=None),
            stale_accounts=self._stale_aliases(coverage, accounts, day),
            not_included=not_included,
        )

    # A valued account is dated by its valuation alone, an unvalued one by its other snapshots (an
    # empty covered valuation snapshot does not date it); see docs/SPEC.md "Views".
    @staticmethod
    def _dating_coverage(
        coverage: list[SnapshotCoverage], valued: set[str]
    ) -> list[SnapshotCoverage]:
        return [
            c
            for c in coverage
            if not (
                (c.kind is SnapshotKind.POSITIONS and c.account_id in valued)
                or (c.kind is SnapshotKind.VALUATIONS and c.account_id not in valued)
            )
        ]

    def _in_source(self, account_id: str, accounts: dict[str, Account], source: str | None) -> bool:
        return source is None or self._source_of(account_id, accounts) == source

    def _coverage(
        self,
        day: date,
        kind: SnapshotKind,
        accounts: dict[str, Account],
        member: str | None,
        source: str | None = None,
    ) -> list[SnapshotCoverage]:
        scoped = self._scoped_coverage(self._ledger.get_coverage(day, kind), accounts, member)
        return [c for c in scoped if self._in_source(c.account_id, accounts, source)]

    def _has_snapshot_on(self, day: date, accounts: dict[str, Account], member: str) -> bool:
        coverage = self._scoped_coverage(self._ledger.get_coverage(as_of=day), accounts, member)
        return any(c.as_of == day for c in coverage)

    def net_worth_series(
        self, start: date | None = None, end: date | None = None, member: str | None = None
    ) -> list[NetWorthPoint]:
        points: list[NetWorthPoint] = []
        accounts = self._account_lookup()
        for day in self._ledger.snapshot_dates(start, end):
            # A member's series has points only on dates an account in the view has a snapshot.
            if member is not None and not self._has_snapshot_on(day, accounts, member):
                continue
            worth = self.net_worth(day, member)
            points.append(NetWorthPoint(as_of=day, total=worth.total, complete=worth.complete))
        return points

    @staticmethod
    def _source_id(account: Account | None) -> str:
        return account.source_id if account else UNKNOWN_SOURCE

    def _source_of(self, account_id: str, accounts: dict[str, Account]) -> str:
        return self._source_id(accounts.get(account_id))

    def _source_name(self, source_id: str) -> str:
        if source_id == UNKNOWN_SOURCE:
            return UNKNOWN_SOURCE_NAME
        return self._source_names.get(source_id, source_id)

    def _source_tabs(
        self,
        valuations: list[tuple[AccountValuation, Decimal]],
        positions: list[tuple[PositionSnapshot, Decimal]],
        accounts: dict[str, Account],
    ) -> list[SourceTab]:
        ids = {self._source_of(v.account_id, accounts) for v, _ in valuations} | {
            self._source_of(p.account_id, accounts) for p, _ in positions
        }
        return sorted(
            (SourceTab(id=i, name=self._source_name(i)) for i in ids),
            key=lambda tab: (tab.name, tab.id),
        )

    # A source is known when configured, held by a ledger account or shown as a tab.
    def _narrow_to_source(
        self,
        valuations: list[tuple[AccountValuation, Decimal]],
        positions: list[tuple[PositionSnapshot, Decimal]],
        accounts: dict[str, Account],
        tabs: list[SourceTab],
        source: str,
    ) -> tuple[list[tuple[AccountValuation, Decimal]], list[tuple[PositionSnapshot, Decimal]]]:
        known = {a.source_id for a in accounts.values()} | set(self._source_names)
        if source not in known | {tab.id for tab in tabs}:
            raise UnknownSourceError(source)
        return (
            [(v, w) for v, w in valuations if self._in_source(v.account_id, accounts, source)],
            [(p, w) for p, w in positions if self._in_source(p.account_id, accounts, source)],
        )

    def holdings(
        self, as_of: date | None = None, member: str | None = None, *, source: str | None = None
    ) -> Holdings:
        day = self._resolve_date(as_of)
        accounts = self._account_lookup()
        valuations = self._scoped_valuations(day, accounts, member)
        valued = {v.account_id for v, _ in valuations}
        positions = self._scoped_positions(day, accounts, member, valued)
        tabs = self._source_tabs(valuations, positions, accounts)
        if source is not None:
            valuations, positions = self._narrow_to_source(
                valuations, positions, accounts, tabs, source
            )
        collector = _Collector(warnings=[])
        splits = [self._split_valuation(v, w, collector) for v, w in valuations]
        converted = [
            (p, w, self._convert(p.market_value, p.as_of, collector)) for p, w in positions
        ]
        total = self._sum(
            [v.base for _, _, v in converted if v.base is not None]
            + [s.invested for s in splits if s.invested is not None]
        )
        by_class: dict[AssetClass | AllocationBucket, list[Money]] = defaultdict(list)
        by_currency: dict[str, list[Money]] = defaultdict(list)
        rows: list[HoldingRow] = []
        for split in splits:
            if split.invested is not None:
                by_class[AllocationBucket.ACCOUNT_VALUATION].append(split.invested)
                by_currency[split.valuation.total_value.currency].append(split.invested)
            account = accounts.get(split.valuation.account_id)
            rows.append(
                self._valuation_row(
                    split,
                    total,
                    account,
                    collector,
                    self._account_share(account, split.weight, member),
                )
            )
        for position, weight, value in converted:
            if value.base is not None:
                by_class[position.instrument.asset_class].append(value.base)
                by_currency[position.market_value.currency].append(value.base)
            account = accounts.get(position.account_id)
            rows.append(
                self._holding_row(
                    position,
                    value,
                    total,
                    account,
                    collector,
                    self._account_share(account, weight, member),
                )
            )
        coverage = self._dating_coverage(
            self._coverage(day, SnapshotKind.POSITIONS, accounts, member, source)
            + self._coverage(day, SnapshotKind.VALUATIONS, accounts, member, source),
            valued,
        )
        return Holdings(
            rows=rows,
            by_asset_class={k: self._sum(v) for k, v in sorted(by_class.items())},
            by_currency={k: self._sum(v) for k, v in sorted(by_currency.items())},
            total=total,
            complete=collector.complete,
            warnings=collector.warnings,
            data_as_of=max((c.as_of for c in coverage), default=None),
            stale_accounts=self._stale_aliases(coverage, accounts, day),
            tabs=tabs,
        )

    # Cost less cash is the cost of what is invested; the gain is total value less cost either
    # way, and its percentage is relative to that invested cost. See docs/SPEC.md "Views".
    def _valuation_row(
        self,
        split: _ValuationSplit,
        total: Money,
        account: Account | None,
        collector: _Collector,
        account_share: Decimal | None,
    ) -> HoldingRow:
        valuation, invested = split.valuation, split.invested
        source_id = self._source_id(account)
        value = replace(split.total, base=invested)
        cost: Converted | None = None
        gain = None
        gain_pct = None
        if valuation.cost is not None:
            full_cost = self._convert(valuation.cost, valuation.as_of, collector, in_total=False)
            invested_cost = _less_cash(full_cost.base, split.cash)
            cost = replace(full_cost, base=invested_cost)
            if invested is not None and invested_cost is not None:
                gain = Money(invested.amount - invested_cost.amount, self._base_currency)
                if invested_cost.amount > 0:
                    gain_pct = gain.amount / invested_cost.amount
        share = None
        if invested is not None and total.amount != 0:
            share = invested.amount / total.amount
        return HoldingRow(
            account_alias=account.alias if account else valuation.account_id,
            source_id=source_id,
            source_name=self._source_name(source_id),
            owner=account.owner if account else UNKNOWN_OWNER,
            symbol="",
            isin=None,
            asset_class=None,
            as_of=valuation.as_of,
            quantity=None,
            price=None,
            value=value,
            cost=cost,
            gain=gain,
            gain_pct=gain_pct,
            share=share,
            account_share=account_share,
            kind=HoldingKind.VALUATION,
        )

    def _holding_row(
        self,
        position: PositionSnapshot,
        value: Converted,
        total: Money,
        account: Account | None,
        collector: _Collector,
        account_share: Decimal | None,
    ) -> HoldingRow:
        source_id = self._source_id(account)
        cost = (
            None
            if position.cost_basis is None
            else self._convert(position.cost_basis, position.as_of, collector, in_total=False)
        )
        gain = None
        if cost is not None and value.base is not None and cost.base is not None:
            gain = Money(value.base.amount - cost.base.amount, self._base_currency)
        share = None
        if value.base is not None and total.amount != 0:
            share = value.base.amount / total.amount
        return HoldingRow(
            account_alias=account.alias if account else position.account_id,
            source_id=source_id,
            source_name=self._source_name(source_id),
            owner=account.owner if account else UNKNOWN_OWNER,
            symbol=position.instrument.symbol,
            isin=position.instrument.isin,
            asset_class=position.instrument.asset_class,
            as_of=position.as_of,
            quantity=position.quantity,
            price=position.price,
            value=value,
            cost=cost,
            gain=gain,
            gain_pct=self._gain_pct(value, cost),
            share=share,
            account_share=account_share,
        )

    # Same-currency gains are computed natively so they survive a missing rate.
    @staticmethod
    def _gain_pct(value: Converted, cost: Converted | None) -> Decimal | None:
        if cost is None:
            return None
        if cost.native.currency == value.native.currency:
            numerator, denominator = value.native.amount - cost.native.amount, cost.native.amount
        elif value.base is not None and cost.base is not None:
            numerator, denominator = value.base.amount - cost.base.amount, cost.base.amount
        else:
            return None
        return None if denominator == 0 else numerator / denominator

    def cash(self, as_of: date | None = None, member: str | None = None) -> CashView:
        day = self._resolve_date(as_of)
        accounts = self._account_lookup()
        balances = self._scoped_balances(day, accounts, member)
        last_imports = self._ledger.latest_import_per_account()
        collector = _Collector(warnings=[])
        rows = [
            self._cash_row(b, accounts, last_imports, collector, w, member) for b, w in balances
        ]
        coverage = self._coverage(day, SnapshotKind.BALANCES, accounts, member)
        return CashView(
            rows=rows,
            total=self._sum([r.balance.base for r in rows if r.balance.base is not None]),
            complete=collector.complete,
            warnings=collector.warnings,
            data_as_of=max((c.as_of for c in coverage), default=None),
            stale_accounts=self._stale_aliases(coverage, accounts, day),
        )

    def _cash_row(
        self,
        balance: BalanceSnapshot,
        accounts: dict[str, Account],
        last_imports: dict[str, datetime],
        collector: _Collector,
        weight: Decimal,
        member: str | None,
    ) -> CashRow:
        account = accounts.get(balance.account_id)
        return CashRow(
            account_alias=account.alias if account else balance.account_id,
            owner=account.owner if account else UNKNOWN_OWNER,
            currency=balance.balance.currency,
            balance=self._convert(balance.balance, balance.as_of, collector),
            as_of=balance.as_of,
            last_import=last_imports.get(balance.account_id),
            account_share=self._account_share(account, weight, member),
        )
