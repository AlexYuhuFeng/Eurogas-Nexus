"""A benchmark's methodology, one version: what it prices, how a period's value is formed.

A contract priced on a benchmark names a series (``beach-supply/v1`` ``benchmark.series``) and
an averaging rule (``price-terms/v1`` ``index``). The series itself has a methodology kept by
whoever publishes it: which product it prices (day-ahead, month-ahead), how a delivery day's
or a delivery month's value is formed, the unit and since when. The desk records each version
it relies on here, in its own words, with where the methodology is written down; the product
never fetches or copies a publisher's document. A licensed series' values still enter only
through the customer's own entitlement (typed by hand or imported from the customer's file).

Pure and exact: no clock, no store. :func:`public_value` forms a period's value from public
prices the product already holds under the firm's consent, and says why when it cannot.

基准方法：基准价格的产品、取值规则、单位与生效日期；按版本记录，纯计算。
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from eurogas_nexus.domain.contracts.price_terms import INDEX_NAMES, PriceIndex

SCHEMA = "benchmark-methodology/v1"

Product = Literal["day_ahead", "weekend", "bom", "month_ahead", "pricing_month"]
Averaging = Literal[
    "delivery_day", "month_before_delivery", "delivery_month", "last_n_trading_days",
    "pricing_month",
]
#: The stored tenor a public source of each product is filed under (``public_prices``).
PUBLIC_TENORS = {"day_ahead": "day-ahead", "month_ahead": "month-ahead"}
#: The currency each index is published in.
HUB_CURRENCY = {"NBP": "GBP", "TTF": "EUR", "THE": "EUR", "PEG": "EUR", "ZTP": "EUR",
                "PSV": "EUR", "PVB": "EUR", "CEGH": "EUR", "HH": "USD", "BRENT": "USD",
                "JKM": "USD"}
#: The fields a version is compared on, in the order a change is described.
FIELDS = (
    "label", "hub", "product", "averaging", "n_days", "licence", "unit", "value_rule_en",
    "value_rule_zh_cn", "definition_en", "definition_zh_cn", "reference", "public_source",
    "effective_from",
)
_WORDS = {
    "product": {"day_ahead": "day-ahead", "weekend": "weekend", "bom": "balance-of-month",
                "month_ahead": "month-ahead", "pricing_month": "settlement of a pricing month"},
    "averaging": {
        "delivery_day": "the value of each delivery day",
        "month_before_delivery": "the average over the month before delivery",
        "delivery_month": "the average over the delivery month",
        "last_n_trading_days": "the average over the last N trading days before delivery",
        "pricing_month": "the settlement of the pricing month",
    },
}

Key = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]
Text = Annotated[str, Field(min_length=1, max_length=600)]
ShortText = Annotated[str, Field(min_length=1, max_length=128)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class PublicSource(_Model):
    """Where the product holds a public series' prices: the stored product name.

    ``product`` is the observation store's product (``PVB day-ahead``, ``PVB month-ahead``):
    prices the firm fetches from a public publication under its own written consent.
    """

    product: Annotated[str, Field(min_length=3, max_length=32)]
    tenor: Literal["day-ahead", "month-ahead"]


class Methodology(_Model):
    """One version of a benchmark's methodology (``benchmark-methodology/v1``)."""

    schema_: Literal["benchmark-methodology/v1"] = Field(SCHEMA, alias="schema")
    series: Key
    label: ShortText
    hub: Annotated[str, Field(min_length=2, max_length=8)]
    product: Product
    averaging: Averaging
    n_days: int | None = Field(default=None, ge=1, le=60)
    licence: Literal["licensed", "public"]
    #: The unit values are published in (a price unit the unit authority reads).
    unit: Annotated[str, Field(min_length=3, max_length=16)]
    #: How one period's value is formed, in the desk's own words (which day's price, which
    #: trading days, what a weekend or holiday delivery day takes).
    value_rule_en: Text
    value_rule_zh_cn: Text
    definition_en: Text
    definition_zh_cn: Text
    #: Where the methodology is written down (a document's title, version and section as the
    #: desk holds it); never the document itself.
    reference: Annotated[str, Field(min_length=1, max_length=240)]
    effective_from: date
    public_source: PublicSource | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Methodology:
        if self.hub.upper() not in INDEX_NAMES:
            raise ValueError(f"hub {self.hub!r} is not an index the product reads")
        if (self.averaging == "last_n_trading_days") != (self.n_days is not None):
            raise ValueError("'last N trading days' states N, and only that rule does")
        if self.public_source is not None:
            if self.licence != "public":
                raise ValueError("a licensed series has no public source: its values enter "
                                 "through the customer's own entitlement")
            if PUBLIC_TENORS.get(self.product) != self.public_source.tenor:
                raise ValueError(f"a {self.product} series is read from a "
                                 f"{PUBLIC_TENORS.get(self.product, 'matching')} source")
        from eurogas_nexus.domain.market.units import UnitConversionError, canonical_price_unit

        try:
            unit = canonical_price_unit(self.unit)
        except UnitConversionError as exc:
            raise ValueError(f"unit {self.unit!r} is not a price unit the product reads") from exc
        currency = "GBP" if unit.upper().startswith("GBP") else unit.split("/")[0].upper()
        expected = HUB_CURRENCY.get(self.hub.upper())
        if expected is not None and currency != expected:
            raise ValueError(f"{self.hub.upper()} is priced in {expected}, not {currency}")
        return self

    def words(self) -> str:
        """``NBP day-ahead: the value of each delivery day`` (the rule in a line)."""

        rule = _WORDS["averaging"][self.averaging]
        if self.n_days is not None:
            rule = rule.replace("N", str(self.n_days))
        return f"{INDEX_NAMES[self.hub.upper()]} {_WORDS['product'][self.product]}: {rule}"

    def body(self) -> dict[str, Any]:
        """The stored form (strings for dates)."""

        return self.model_dump(mode="json", by_alias=True)


def _shown(name: str, value: Any) -> str:
    if value is None:
        return "none"
    if name in _WORDS:
        return _WORDS[name].get(value, str(value))
    if isinstance(value, dict):
        return ", ".join(f"{key} {val}" for key, val in value.items())
    return str(value)


def differences(before: Methodology | None, after: Methodology) -> list[dict[str, Any]]:
    """Each field that changed, before and after, in words (empty when nothing changed)."""

    if before is None:
        return [{"field": "series", "before": None, "after": after.series,
                 "words": f"{after.label}: first methodology recorded"}]
    old, new = before.body(), after.body()
    out = []
    for name in FIELDS:
        if old.get(name) != new.get(name):
            out.append({
                "field": name, "before": old.get(name), "after": new.get(name),
                "words": f"{name.replace('_', ' ')}: {_shown(name, old.get(name))} -> "
                         f"{_shown(name, new.get(name))}",
            })
    return out


def fit(methodology: Methodology, index: PriceIndex | None, licence: str) -> list[str]:
    """Where a contract's index and licence differ from the methodology (empty: they fit)."""

    if index is None:
        return ["the contract's price has no index"]
    gaps = []
    if index.index.upper() != methodology.hub.upper():
        gaps.append(f"the contract reads {index.index.upper()}; the series is "
                    f"{methodology.hub.upper()}")
    if index.product != methodology.product:
        gaps.append(f"the contract reads the {_WORDS['product'][index.product]} product; the "
                    f"series prices {_WORDS['product'][methodology.product]}")
    if index.averaging != methodology.averaging or index.n_days != methodology.n_days:
        gaps.append(f"the contract takes {_WORDS['averaging'][index.averaging]}; the series' "
                    f"methodology forms {_WORDS['averaging'][methodology.averaging]}")
    if licence != methodology.licence:
        gaps.append(f"the contract says {licence}; the series is {methodology.licence}")
    return gaps


def in_force(versions: list[tuple[int, Methodology]], day: date) -> tuple[int, Methodology] | None:
    """The version in force on ``day``: the latest effective on or before it (ties: highest)."""

    held = [item for item in versions if item[1].effective_from <= day]
    if not held:
        return None
    return max(held, key=lambda item: (item[1].effective_from, item[0]))


# ------------------------------------------------------------------------- public values


@dataclass(frozen=True)
class Point:
    """One held public price: the day it was traded or published, what it delivers, value."""

    price_day: date
    delivery_start: date
    value: Decimal


@dataclass(frozen=True)
class PublicValue:
    """A period's value formed from held public prices, or why there is none."""

    value: Decimal | None
    count: int
    first: date | None
    last: date | None
    words: str

    @property
    def available(self) -> bool:
        return self.value is not None


def _missing(words: str, count: int = 0) -> PublicValue:
    return PublicValue(None, count, None, None, f"not available: {words}")


def _mean(values: list[Decimal]) -> Decimal:
    return (sum(values, Decimal(0)) / Decimal(len(values))).quantize(Decimal("0.000001"))


def public_value(methodology: Methodology, day: date, points: list[Point], *,
                 held_through: date | None) -> PublicValue:
    """The benchmark value gas day ``day`` is priced on, formed as the methodology says.

    ``points`` are the held prices of the methodology's public source; ``held_through`` is the
    latest day any of them was traded or published. A month's average is formed only once the
    month is over in the store (a price held for a later day), never from part of it.
    """

    if methodology.public_source is None:
        return _missing(f"no public source of {methodology.label} is held; enter the value by "
                        "hand or import it")
    first_of_month = day.replace(day=1)
    last_of_month = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    if methodology.averaging == "delivery_day":
        found = [point for point in points if point.delivery_start == day]
        if not found:
            return _missing(f"{methodology.label} for {day.isoformat()} is not held")
        newest = max(found, key=lambda point: point.price_day)
        return PublicValue(newest.value, 1, newest.price_day, newest.price_day,
                           f"{methodology.label} for {day.isoformat()}, traded "
                           f"{newest.price_day.isoformat()}")
    if methodology.averaging == "month_before_delivery":
        month_before_end = first_of_month - timedelta(days=1)
        month_before_start = month_before_end.replace(day=1)
        closes = {point.price_day: point.value for point in points
                  if point.delivery_start == first_of_month
                  and month_before_start <= point.price_day <= month_before_end}
        if held_through is None or held_through <= month_before_end:
            return _missing(f"the month before delivery ({month_before_start:%Y-%m}) is not "
                            f"over in the held prices; {len(closes)} close(s) held so far",
                            len(closes))
        if not closes:
            return _missing(f"no {methodology.label} close for {first_of_month:%Y-%m} traded in "
                            f"{month_before_start:%Y-%m} is held")
        return PublicValue(_mean(list(closes.values())), len(closes), min(closes), max(closes),
                           f"average of {len(closes)} {methodology.label} close(s) for "
                           f"{first_of_month:%Y-%m} traded {min(closes).isoformat()} to "
                           f"{max(closes).isoformat()}")
    if methodology.averaging == "delivery_month":
        by_day = {point.delivery_start: point.value for point in points
                  if first_of_month <= point.delivery_start <= last_of_month}
        wanted = last_of_month.day
        if len(by_day) < wanted:
            return _missing(f"{len(by_day)} of the {wanted} delivery days of "
                            f"{first_of_month:%Y-%m} are held; the month's average is formed "
                            "once every day is", len(by_day))
        return PublicValue(_mean(list(by_day.values())), wanted, first_of_month, last_of_month,
                           f"average of {wanted} daily {methodology.label} values for "
                           f"{first_of_month:%Y-%m}")
    return _missing(f"the product does not form '{_WORDS['averaging'][methodology.averaging]}' "
                    "from public prices; enter the value by hand or import it")


__all__ = [
    "FIELDS", "HUB_CURRENCY", "PUBLIC_TENORS", "SCHEMA", "Methodology", "Point",
    "PublicSource", "PublicValue", "differences", "fit", "in_force", "public_value",
]
