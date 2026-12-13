"""What a mandate still lets its trader deal in physical gas at a hub and month."""

from __future__ import annotations

from datetime import date
from math import inf

import pytest

from eurogas_nexus.domain.risk.limits import (
    Mandate,
    MandateLeg,
    allows_physical,
    mandate_usage,
    trade_room,
)

TODAY = date(2026, 11, 17)
NOV = (date(2026, 11, 1), date(2026, 11, 30))


def _leg(
    kind: str, mwh_per_day: float, *, hub: str = "TTF", book: str = "b1", **more
) -> MandateLeg:
    return MandateLeg(f"{kind}-{mwh_per_day}", kind, hub, book, "", *NOV, mwh_per_day, **more)


def _room(mandate: Mandate, *legs: MandateLeg, hub: str = "TTF", month: str = "2026-11"):
    return trade_room(mandate_usage(mandate, legs, today=TODAY), hub, month)


def _mandate(**terms) -> Mandate:
    return Mandate(
        **({"mandate_id": "M1", "trader": "t", "display_name": "T", "book_ids": ("b1",)} | terms)
    )


def test_a_mandate_with_no_size_and_no_band_holds_nothing() -> None:
    assert _room(_mandate(), _leg("physical", 1000.0)) == (inf, inf)


def test_size_leaves_what_the_net_position_has_not_used_either_way() -> None:
    # 14 gas days of November are left: 14,000 MWh long of a 20,000 MWh mandate.
    assert _room(_mandate(max_net_mwh_per_month=20_000.0), _leg("physical", 1000.0)) == (
        6_000.0,
        34_000.0,
    )
    # A month with no open leg has the whole size either way.
    assert _room(
        _mandate(max_net_mwh_per_month=20_000.0), _leg("physical", 1000.0), month="2026-12"
    ) == (20_000.0, 20_000.0)


def test_a_position_over_its_size_may_only_come_back() -> None:
    assert _room(_mandate(max_net_mwh_per_month=10_000.0), _leg("physical", 1000.0)) == (
        0.0,
        24_000.0,
    )


def test_an_index_priced_contract_counts_at_its_index_hub() -> None:
    leg = _leg("physical", 1000.0, hub="NBP", index_hub="TTF")
    mandate = _mandate(max_net_mwh_per_month=20_000.0)
    assert _room(mandate, leg, hub="NBP") == (6_000.0, 34_000.0)
    assert _room(mandate, leg, hub="TTF") == (34_000.0, 6_000.0)


def test_the_hedge_band_is_not_part_of_the_room() -> None:
    legs = (_leg("physical", 1000.0), _leg("financial", -900.0))
    band = _mandate(min_hedge_ratio_pct=40.0, max_hedge_ratio_pct=80.0)
    assert _room(band, *legs) == (inf, inf)
    # Paper counts in the net position the size is measured on, as on the limits screen.
    assert _room(_mandate(max_net_mwh_per_month=8_000.0), *legs) == (6_600.0, 9_400.0)


@pytest.mark.parametrize(
    ("terms", "hub", "day", "allowed"),
    [
        ({}, "TTF", date(2026, 11, 20), True),
        ({"hubs": ("NBP", "ttf")}, "TTF", date(2026, 11, 20), True),
        ({"hubs": ("NBP",)}, "TTF", date(2026, 11, 20), False),
        ({"physical_allowed": False}, "TTF", date(2026, 11, 20), False),
        ({"instruments": ("future", "swap")}, "TTF", date(2026, 11, 20), False),
        ({"instruments": ("Physical", "swap")}, "TTF", date(2026, 11, 20), True),
        ({"valid_until": date(2026, 11, 19)}, "TTF", date(2026, 11, 19), True),
        ({"valid_until": date(2026, 11, 19)}, "TTF", date(2026, 11, 20), False),
        ({"max_tenor_months": 0}, "TTF", date(2026, 11, 30), True),
        ({"max_tenor_months": 0}, "TTF", date(2026, 12, 1), False),
    ],
)
def test_where_and_when_a_mandate_lets_physical_gas_be_dealt(terms, hub, day, allowed) -> None:
    assert allows_physical(_mandate(**terms), hub, day, today=TODAY) is allowed
