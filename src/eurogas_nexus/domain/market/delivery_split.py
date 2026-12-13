"""How a multi-day trade's energy is spread over its gas days: one rule for every reader.

A trade that delivers over several gas days holds one exact total (MWh). How much of it falls
on each gas day depends on how the contract states its quantity:

- **By hours** (``BY_HOURS``): a quantity per hour, as the continental hubs trade (MW, kWh/h).
  Each gas day delivers the rate times its own hours, so the gas day that holds the autumn
  clock change (25 hours) delivers 25/24 of a normal day and the spring one (23 hours) 23/24.
  A 100 MW TTF October 2026 month is 745 hours, 74,500 MWh: 2,400 MWh on a normal gas day and
  2,500 on the gas day that starts 24 Oct 2026 06:00 CEST.
- **By days** (``BY_DAYS``): a fixed quantity per gas day, as NBP trades (therms per day), or a
  contract whose quantity unit says per day (MWh/d, th/d). Every gas day carries the same
  share, whatever its length.

Which one a trade follows (:func:`spread_basis`): the trade's own quantity unit when it says
so (per hour or per day); otherwise, for a total (MWh, therms, lots) or no unit at all, the
hub's native quantity unit from the hub registry (``domain/ontology/markets``: ``MW`` at the
continental hubs, ``th/d`` at NBP). A market whose gas day is not modelled, or a hub the
registry does not hold and whose unit does not say per hour, is spread by days, as every
reader did before this module.

Exact decimals, and the parts add up to the total exactly. Each gas day's part is the
difference of the running total rounded to :data:`QUANTUM` (1 Wh, the precision deal capture
stores totals in), half to even, with the last running total the trade's total itself. So the
parts of any run of gas days add up exactly to that run's running totals, the whole trade adds
up to its total to the last digit, and no gas day is more than one quantum from its exact share.
Any rounding remainder lands deterministically on the day where the running total crosses a
quantum, never on an arbitrary "last day".

Gas-day boundaries and lengths come from :mod:`eurogas_nexus.domain.market.gas_day` (23 and
25 hour days included); nothing here re-implements them.

本模块是多日交易在各燃气日之间分配能量的唯一规则：按小时报价（MW）的欧陆枢纽按每个
燃气日的实际小时数分配（夏令时切换日 23/25 小时），按日报价（NBP 撇姆/日）或数量单位
注明“每日”的合同每日等量。精确小数；以累计值四舍五入求差，各日之和精确等于总量。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal
from functools import lru_cache

from eurogas_nexus.domain.market.gas_day import (
    DEFAULT_GAS_DAY_CALENDAR,
    GAS_DAY_CALENDARS,
    gas_day_start_for_date,
)

BY_HOURS = "hours"
BY_DAYS = "days"
SPREAD_BASES = (BY_HOURS, BY_DAYS)
#: The precision a gas day's part is rounded to: 1 Wh (deal capture stores totals to 1e-6 MWh).
QUANTUM = Decimal("0.000001")
#: Enough digits for any desk total (up to 1e12 MWh at 1e-6) times hours, with room to spare.
_CONTEXT = Context(prec=50)

#: Quantity units that state a rate per hour (spread by hours).
_PER_HOUR = frozenset({"MW", "KWH/H", "MWH/H", "MW/H"})


def _unit_basis(unit: str | None) -> str | None:
    """``BY_HOURS`` or ``BY_DAYS`` when ``unit`` says which; ``None`` for a total or no unit."""

    text = (unit or "").strip().upper().replace(" ", "")
    if not text:
        return None
    if text in _PER_HOUR:
        return BY_HOURS
    if text.endswith(("/D", "/DAY")):
        return BY_DAYS
    return None


def hub_calendar(hub: str | None) -> str | None:
    """The hub's gas-day calendar from the hub registry; ``None`` when it has none we model.

    An unknown hub reads the default EU calendar (every European gas hub uses it).
    """

    from eurogas_nexus.domain.ontology.markets import find_market

    market = find_market(hub or "")
    if market is None:
        return DEFAULT_GAS_DAY_CALENDAR
    return market.calendar if market.calendar in GAS_DAY_CALENDARS else None


def spread_basis(hub: str | None, quantity_unit: str | None = None) -> str:
    """How a trade at ``hub`` stated in ``quantity_unit`` is spread over its gas days.

    The trade's own unit decides when it is a rate per hour (MW, kWh/h) or per day (MWh/d,
    th/d). A total (MWh, th, lots) or no unit takes the hub's native quantity unit: by hours
    at the continental hubs (MW), by days at NBP (th/d). A market whose gas day is not
    modelled is spread by days; so is a hub outside the registry unless its unit says per hour
    (counted on the default EU gas day).
    """

    from eurogas_nexus.domain.ontology.markets import find_market

    if hub_calendar(hub) is None:
        # A market whose gas day is not modelled has no hours to count: equal per gas day.
        return BY_DAYS
    stated = _unit_basis(quantity_unit)
    if stated is not None:
        return stated
    market = find_market(hub or "")
    if market is None:
        # A hub outside the registry with no unit: equal per gas day, the rule before.
        return BY_DAYS
    return _unit_basis(market.quantity_unit) or BY_DAYS


def gas_day_hours(day: date, calendar: str = DEFAULT_GAS_DAY_CALENDAR) -> Decimal:
    """Hours of the gas day that starts on ``day`` (23, 24 or 25), exactly."""

    start = gas_day_start_for_date(day, calendar)
    end = gas_day_start_for_date(day + timedelta(days=1), calendar)
    return Decimal(int((end - start).total_seconds())) / Decimal(3600)


@lru_cache(maxsize=4096)
def _running_totals(
    total: Decimal, first: date, last: date, basis: str, calendar: str
) -> tuple[Decimal, ...]:
    """Running totals after each gas day ``first``..``last`` (index 0 is after ``first``).

    Each is ``total x weight so far / whole weight`` rounded to :data:`QUANTUM`; the last is
    ``total`` itself, so the differences add up to ``total`` exactly.
    """

    days = (last - first).days + 1
    if basis == BY_HOURS:
        weights = [gas_day_hours(first + timedelta(days=k), calendar) for k in range(days)]
    else:
        weights = [Decimal(1)] * days
    whole = sum(weights, Decimal(0))
    out: list[Decimal] = []
    so_far = Decimal(0)
    for k, weight in enumerate(weights):
        so_far += weight
        if k == days - 1:
            out.append(total)
        else:
            share = _CONTEXT.divide(_CONTEXT.multiply(total, so_far), whole)
            out.append(share.quantize(QUANTUM, rounding=ROUND_HALF_EVEN, context=_CONTEXT))
    return tuple(out)


@dataclass(frozen=True)
class DeliverySplit:
    """One trade's exact total over its gas days ``first``..``last`` (inclusive), and how it
    is spread over them (``basis``: ``hours`` or ``days``, on ``calendar``'s gas days).

    The total carries the trade's sign (a sale is negative). A window asked of it outside
    ``first``..``last`` delivers nothing there.
    """

    total_mwh: Decimal
    first: date
    last: date
    basis: str = BY_HOURS
    calendar: str = DEFAULT_GAS_DAY_CALENDAR

    def __post_init__(self) -> None:
        if self.last < self.first:
            raise ValueError("a delivery's last gas day is before its first")
        if self.basis not in SPREAD_BASES:
            raise ValueError(f"spread basis must be one of {', '.join(SPREAD_BASES)}")
        if not isinstance(self.total_mwh, Decimal):
            raise TypeError("total_mwh must be a Decimal (exact)")

    @property
    def gas_days(self) -> int:
        return (self.last - self.first).days + 1

    def _totals(self) -> tuple[Decimal, ...]:
        return _running_totals(self.total_mwh, self.first, self.last, self.basis, self.calendar)

    def between(self, start: date, stop: date) -> Decimal:
        """MWh delivered in the gas days ``start``..``stop`` (inclusive), exactly."""

        start, stop = max(start, self.first), min(stop, self.last)
        if stop < start:
            return Decimal(0)
        totals = self._totals()
        before = totals[(start - self.first).days - 1] if start > self.first else Decimal(0)
        return totals[(stop - self.first).days] - before

    def on(self, day: date) -> Decimal:
        """MWh delivered on the gas day ``day`` (zero outside the delivery)."""

        return self.between(day, day)

    def parts(self) -> list[tuple[date, Decimal]]:
        """(gas day, MWh) for every gas day of the delivery; they add up to the total."""

        totals = self._totals()
        out, before = [], Decimal(0)
        for k, running in enumerate(totals):
            out.append((self.first + timedelta(days=k), running - before))
            before = running
        return out


def delivery_split(
    total_mwh: Decimal,
    first: date,
    last: date,
    *,
    hub: str | None,
    quantity_unit: str | None = None,
) -> DeliverySplit:
    """The split of a trade at ``hub`` (its quantity stated in ``quantity_unit``, if known)."""

    basis = spread_basis(hub, quantity_unit)
    calendar = hub_calendar(hub) or DEFAULT_GAS_DAY_CALENDAR
    return DeliverySplit(Decimal(total_mwh), first, last, basis, calendar)


def split_by_gas_day(
    total_mwh: Decimal,
    first: date,
    last: date,
    *,
    hub: str | None,
    quantity_unit: str | None = None,
) -> list[tuple[date, Decimal]]:
    """(gas day, MWh) for each gas day ``first``..``last``; exact, adding up to the total."""

    return delivery_split(total_mwh, first, last, hub=hub, quantity_unit=quantity_unit).parts()
