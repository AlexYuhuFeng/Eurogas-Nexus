"""A beach supply contract's terms (``beach-supply/v1``), one strictly validated block.

The desk buys an upstream seller's production at a beach terminal and is the shipper there:
it takes the gas at the terminal's entry point into a hub's system, holds the entry capacity,
and sells or balances at the hub. Every contract can be different, so the terms are elements
(the modules of ``domain/beach``), the way the regas contract is written:

- **parties**: the seller, the desk's role (shipper) and who nominates the production;
- **entry point**: the terminal's entry point, its system (GB or continental) and its hub;
- **quantity**: the daily contract quantity in the unit the contract is written in (th/d at
  NBP, MWh/d or kWh/h on the continent), a tolerance around it, optional take-or-pay and
  make-up;
- **price**: fixed, or a benchmark plus a premium or less a discount
  (``domain/contracts/price_terms.PriceTerms``) with where the benchmark comes from: a
  ``licensed`` assessment enters only through the customer's own entitlement (typed by hand or
  imported from the customer's exported file), a ``public`` one may be read where the product
  holds it;
- **capacity plan**: ordered stages, each a cumulative share of the expected flow, a capacity
  product, a booking window (opens and closes, local time of the entry point's system) and
  who books it; and the overrun charge if flow exceeds what is held;
- **pass-back**: the costs the seller bears, each at cost, as a share, or at a rate.

Quantities and money are Decimal, written as strings in the stored block. The time zone of a
booking window follows the system: UK time (Europe/London) for GB, CET/CEST
(Europe/Berlin, by date) on the continent, unless the contract names another.

海滩供气合同条款：参与方、入口点、日合同量与容差、价格（固定或基准加升贴水）、
分阶段容量计划（预订窗口含时区）与成本转回条款。
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from eurogas_nexus.domain.beach.quantities import per_day_currency
from eurogas_nexus.domain.contracts.price_terms import PriceTerms
from eurogas_nexus.domain.ontology.markets import canonical_hub, european_gas_hubs
from eurogas_nexus.domain.route_cost.tariff_units import parse_unit

SCHEMA = "beach-supply/v1"

#: The local time a system's booking windows are stated in.
SYSTEM_ZONE = {"GB": "Europe/London", "continental": "Europe/Berlin"}
#: The TSO's nomination times when the contract states none, local to the system's zone:
#: the deadline for day D on D-1 and the last renomination time on D, with the rule's source.
#: GB: UNC TPD Section C 1.2 (Input Nomination Time 14:30 on the Preceding Day) and C 4.1.3(b)
#: (no renomination later than 03:00 on the Gas Flow Day). Continental: Regulation (EU)
#: 312/2014 Art. 14(1) (13:00 UTC winter, 12:00 UTC summer on D-1, which is 14:00 CET/CEST)
#: and Art. 15(1) (renominations to no earlier than three hours before the end of D); these
#: bind interconnection points, and Art. 18 leaves other entry points to the national rule.
SYSTEM_NOMINATION_TIMES = {
    "GB": (time(14, 30), time(3, 0), "UNC TPD Section C 1.2 and 4.1.3(b)"),
    "continental": (time(14, 0), time(3, 0),
                    "Regulation (EU) 312/2014 Art. 14(1) and 15(1); other than at an "
                    "interconnection point the national rule applies (Art. 18)"),
}
#: The time zones a contract may name instead (an entry point's own operator's zone).
ZONES = frozenset(
    {"Europe/London", "Europe/Berlin", "Europe/Amsterdam", "Europe/Brussels", "Europe/Paris",
     "Europe/Oslo", "Europe/Copenhagen", "Europe/Rome", "Europe/Madrid", "Europe/Vienna"}
)
#: Capacity products, longest first; a stage's window is counted from the first day of the
#: product's period that holds the gas day (gas year from 1 October, calendar quarter, month,
#: the gas day itself).
PRODUCTS = ("annual", "quarterly", "monthly", "daily", "within_day")
#: Units a daily quantity or a capacity may be written in.
QuantityUnit = Literal["MWh/d", "th/d", "kWh/h"]
CapacityUnit = Literal["kWh/d", "kWh/h", "MWh/d", "th/d"]

_KEY = r"^[a-z0-9][a-z0-9_-]{0,31}$"
Key = Annotated[str, Field(pattern=_KEY)]
ShortText = Annotated[str, Field(min_length=1, max_length=128)]
Pct = Annotated[Decimal, Field(ge=0, le=100)]
Money = Annotated[Decimal, Field(ge=-10_000, le=10_000)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


class EntryPoint(_Model):
    """Where the desk takes the gas: a beach terminal's entry point into a hub's system."""

    name: ShortText
    #: The point's key as the capacity bookings and tariff register name it.
    key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
    system: Literal["GB", "continental"]
    hub: Annotated[str, Field(min_length=2, max_length=8)]

    @field_validator("hub")
    @classmethod
    def _hub(cls, value: str) -> str:
        hub = canonical_hub(value)
        if hub is None or hub not in european_gas_hubs():
            raise ValueError(f"hub {value!r} is not a European gas hub the product reads")
        return hub

    @model_validator(mode="after")
    def _system(self) -> EntryPoint:
        if (self.system == "GB") != (self.hub == "NBP"):
            raise ValueError("a GB entry point feeds NBP, and only a GB point does")
        return self


class TakeOrPay(_Model):
    """The share of the contract quantity the desk pays for whether taken or not."""

    pct: Pct
    period: Literal["month", "year", "contract"] = "year"


class MakeUp(_Model):
    """Gas paid for under take-or-pay and not taken may be taken later."""

    allowed: bool = True
    within_years: int = Field(default=1, ge=0, le=5)


class Benchmark(_Model):
    """Where the index of a benchmark price comes from.

    ``licensed``: an assessment the customer holds a licence for. The product never fetches,
    embeds or ships it; values enter by hand (who, when) or from the customer's exported file.
    ``public``: a price the product may read where it holds it (an exchange settlement).
    """

    #: The key the desk files values under (``nbp-da-assessment``).
    series: Key
    licence: Literal["licensed", "public"]
    #: How the desk names the series (generic words; no publisher's name is needed).
    label: ShortText


class BookingWindow(_Model):
    """When a stage may be booked: days before the product period starts, at a local time."""

    opens_days_before: int = Field(ge=0, le=800)
    opens_at: time
    closes_days_before: int = Field(ge=0, le=800)
    closes_at: time

    @model_validator(mode="after")
    def _order(self) -> BookingWindow:
        opens = (-self.opens_days_before, self.opens_at)
        closes = (-self.closes_days_before, self.closes_at)
        if opens >= closes:
            raise ValueError("a booking window opens before it closes")
        return self


class CapacityStage(_Model):
    """One step of the capacity plan: book up to ``target_pct`` of the expected flow."""

    key: Key
    label: ShortText
    #: Cumulative share of the expected flow held once this stage is booked.
    target_pct: Annotated[Decimal, Field(gt=0, le=200)]
    product: Literal["annual", "quarterly", "monthly", "daily", "within_day"]
    window: BookingWindow
    booked_by: Literal["desk", "scheduling_agent", "seller"] = "desk"


class Overrun(_Model):
    """The charge for flow above the capacity held, in one of two forms.

    - ``rate`` and ``unit``: a stated tariff (``p/kWh/d``, ``EUR/(kWh/h)/d``), as a TSO's
      tariff or the contract writes it.
    - ``multiplier`` of the ``highest_capacity_price``: the GB form. National Gas charges the
      overrun quantity (the shipper's allocated input above the entry capacity it holds at the
      aggregate entry point) at a multiple of the highest price paid for that day's capacity
      (UNC TPD Section B 2.12; the entry multiplier is 3 since 1 October 2020, UNC 0716). The
      product reads the highest price among the bookings recorded for the day; the TSO takes
      the highest any shipper paid, so its invoice can be higher.
    """

    rate: Annotated[Decimal, Field(ge=0, le=10_000)] | None = None
    unit: Annotated[str, Field(min_length=3, max_length=32)] | None = None
    multiplier: Annotated[Decimal, Field(gt=0, le=20)] | None = None
    of: Literal["highest_capacity_price"] | None = None

    @field_validator("unit")
    @classmethod
    def _readable(cls, value: str | None) -> str | None:
        if value is not None and parse_unit(value) is None:
            raise ValueError(f"overrun unit {value!r} is not a tariff unit the product reads")
        return value

    @model_validator(mode="after")
    def _one_form(self) -> Overrun:
        stated = self.rate is not None or self.unit is not None
        multiple = self.multiplier is not None or self.of is not None
        if stated == multiple:
            raise ValueError("an overrun charge is a rate with its unit, or a multiplier of "
                             "the highest capacity price, not both")
        if stated and (self.rate is None or self.unit is None):
            raise ValueError("an overrun rate states its unit")
        if multiple and (self.multiplier is None or self.of is None):
            raise ValueError("an overrun multiplier says what it multiplies")
        return self


class Nominations(_Model):
    """When the instruction to the scheduling agent is due and when the TSO stops taking it.

    Times are local to the entry point's system and count back from gas day D.
    ``instruction_by``: the scheduling agent's own cut-off for the desk's instruction, where
    the contract or the agent states one. ``deadline_at``: the TSO's nomination deadline;
    ``renominations_until``: the last time a renomination for D is taken, within gas day D (a
    time before the gas day's start hour falls on the next calendar day). Unstated times take
    the system's own (``SYSTEM_NOMINATION_TIMES``).
    """

    instruction_days_before: int = Field(default=1, ge=0, le=7)
    instruction_by: time | None = None
    deadline_days_before: int = Field(default=1, ge=0, le=7)
    deadline_at: time | None = None
    renominations_until: time | None = None


class CapacityPlan(_Model):
    """The entry capacity the desk books, stage by stage, and what overrun costs."""

    capacity_unit: CapacityUnit
    stages: list[CapacityStage] = Field(min_length=1, max_length=8)
    overrun: Overrun | None = None
    #: The zone the windows are stated in; None: the entry point system's own.
    time_zone: str | None = None

    @field_validator("time_zone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in ZONES:
            raise ValueError(f"time zone {value!r} is not one a European entry point uses")
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:  # pragma: no cover - tzdata ships the zones
            raise ValueError(f"time zone {value!r} is not known") from exc
        return value

    @model_validator(mode="after")
    def _ordered(self) -> CapacityPlan:
        keys = [stage.key for stage in self.stages]
        if len(set(keys)) != len(keys):
            raise ValueError("each capacity stage has its own key")
        targets = [stage.target_pct for stage in self.stages]
        if any(later < earlier for earlier, later in zip(targets, targets[1:], strict=False)):
            raise ValueError("stage targets are cumulative: each at least the one before")
        products = [PRODUCTS.index(stage.product) for stage in self.stages]
        if any(later < earlier for earlier, later in zip(products, products[1:], strict=False)):
            raise ValueError("stages run from the longer capacity product to the shorter")
        return self


class PassBack(_Model):
    """One cost the seller bears.

    ``at_cost``: the desk's own cost of the line, in full; ``share``: ``share_pct`` of it;
    ``rate``: ``rate`` per unit of gas taken (an energy tariff unit, ``p/kWh`` or
    ``GBP/MWh``) or per gas day (``GBP/d``).
    """

    line: Literal["entry_capacity", "commodity_charge", "overrun", "imbalance", "other"]
    basis: Literal["at_cost", "share", "rate"]
    share_pct: Pct = Decimal(100)
    rate: Money | None = None
    rate_unit: Annotated[str, Field(min_length=3, max_length=32)] | None = None
    label: ShortText | None = None

    @model_validator(mode="after")
    def _consistent(self) -> PassBack:
        if self.basis == "rate":
            if self.rate is None or not self.rate_unit:
                raise ValueError("a pass-back at a rate states the rate and its unit")
            if not per_day_currency(self.rate_unit):
                parsed = parse_unit(self.rate_unit)
                if parsed is None or parsed.is_capacity:
                    raise ValueError(
                        f"pass-back rate unit {self.rate_unit!r} is neither per unit of gas "
                        "nor per gas day"
                    )
        elif self.rate is not None or self.rate_unit:
            raise ValueError("only a pass-back at a rate states a rate")
        if self.basis == "at_cost" and self.share_pct != 100:
            raise ValueError("a pass-back at cost is the whole cost; use 'share' for part")
        if self.line in {"commodity_charge", "other"} and self.basis != "rate":
            raise ValueError(f"a {self.line} pass-back is at a rate")
        return self


class TemplateRef(_Model):
    """The template a contract was started from (for the reader; the terms stand alone)."""

    key: Key
    version: int = Field(ge=1, le=999)


class BeachSupplyTerms(_Model):
    """Gas bought at a beach entry point, the desk as shipper (``beach-supply/v1``)."""

    schema_: Literal["beach-supply/v1"] = Field(SCHEMA, alias="schema")
    # Parties
    counterparty_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    seller_name: ShortText
    desk_role: Literal["shipper"] = "shipper"
    #: Who nominates the production to the desk.
    nominated_by: Literal["seller", "desk"] = "seller"
    # Delivery
    entry_point: EntryPoint
    period_start: date
    period_end: date
    # Quantity
    quantity_unit: QuantityUnit
    dcq: Annotated[Decimal, Field(gt=0, le=100_000_000)]
    tolerance_pct: Annotated[Decimal, Field(ge=0, le=50)] = Decimal(0)
    take_or_pay: TakeOrPay | None = None
    make_up: MakeUp | None = None
    # Price
    price_terms: PriceTerms
    benchmark: Benchmark | None = None
    # Capacity and costs
    capacity: CapacityPlan
    pass_back: list[PassBack] = Field(default_factory=list, max_length=12)
    nominations: Nominations | None = None
    # Payment
    payment_lag_days: int = Field(default=20, ge=0, le=180)
    financing_rate_pct: Annotated[Decimal, Field(ge=0, le=50)] = Decimal(0)
    template: TemplateRef | None = None

    @model_validator(mode="after")
    def _consistent(self) -> BeachSupplyTerms:
        if self.period_end < self.period_start:
            raise ValueError("period_end is before period_start")
        if (self.period_end - self.period_start).days > 366 * 25:
            raise ValueError("the delivery period is longer than 25 years")
        price = self.price_terms
        if price.basis == "formula":
            raise ValueError("a beach price is fixed or a benchmark plus or less a premium")
        if price.basis == "index":
            if self.benchmark is None:
                raise ValueError("a benchmark price says where the benchmark comes from")
            if price.index.product not in {"day_ahead", "month_ahead"}:
                raise ValueError("a beach benchmark is a day-ahead or month-ahead price")
            if price.index.averaging not in {
                "delivery_day", "delivery_month", "month_before_delivery"
            }:
                raise ValueError(
                    "a beach benchmark is read for each gas day, or as one value per month"
                )
        elif self.benchmark is not None:
            raise ValueError("a fixed price has no benchmark")
        if self.make_up is not None and self.take_or_pay is None:
            raise ValueError("make-up recovers take-or-pay gas; state the take-or-pay first")
        lines = [term.line for term in self.pass_back if term.line != "other"]
        if len(set(lines)) != len(lines):
            raise ValueError("each pass-back line is stated once")
        return self

    # ----------------------------------------------------------------- readings

    @property
    def zone(self) -> str:
        """The zone booking windows are stated in."""

        return self.capacity.time_zone or SYSTEM_ZONE[self.entry_point.system]

    @property
    def hub(self) -> str:
        return self.entry_point.hub

    def min_dcq(self) -> Decimal:
        return self.dcq * (100 - self.tolerance_pct) / 100

    def max_dcq(self) -> Decimal:
        return self.dcq * (100 + self.tolerance_pct) / 100

    def delivers_on(self, day: date) -> bool:
        return self.period_start <= day <= self.period_end

    def stage(self, key: str) -> CapacityStage | None:
        return next((stage for stage in self.capacity.stages if stage.key == key), None)

    def nomination_times(self) -> tuple[time | None, time, time, str]:
        """``(instruction_by, deadline_at, renominations_until, source)`` for this contract."""

        deadline, renominations, source = SYSTEM_NOMINATION_TIMES[self.entry_point.system]
        stated = self.nominations
        if stated is None:
            return None, deadline, renominations, source
        if stated.deadline_at is not None or stated.renominations_until is not None:
            source = "the contract's terms"
        return (stated.instruction_by, stated.deadline_at or deadline,
                stated.renominations_until or renominations, source)

    def pass_back_for(self, line: str) -> PassBack | None:
        return next((term for term in self.pass_back if term.line == line), None)


__all__ = [
    "SCHEMA",
    "SYSTEM_NOMINATION_TIMES",
    "SYSTEM_ZONE",
    "BeachSupplyTerms",
    "Benchmark",
    "BookingWindow",
    "CapacityPlan",
    "CapacityStage",
    "EntryPoint",
    "Nominations",
    "Overrun",
    "PassBack",
]
