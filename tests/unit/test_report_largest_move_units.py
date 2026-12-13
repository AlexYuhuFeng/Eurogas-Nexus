"""The price commentary's "largest move" never ranks hubs by raw numbers in different units.

Owner's rule (2026-12-09): Henry Hub stays in USD/MMBtu; a reader that compares hubs does so on
a stated common basis and never mixes units unconverted. ``commentary.prices`` ranks hubs quoted
in different units by the move relative to the close it started from (no FX rate needed) and
says so; hubs quoted in one unit keep the plain ranking in that unit.

Invented closes. ``commentary.prices`` is pure and reads no clock: the close days are labels,
so no clock is pinned here.
"""

from __future__ import annotations

from eurogas_nexus.application.reports import commentary as rules


def _row(hub: str, close: float, unit: str, day_change: float | None, **kw) -> dict:
    row = {"hub": hub, "product": "Jan-27", "close": close, "unit": unit,
           "day_change": day_change, "period_change": None, "high": None, "low": None,
           "year_ago": None, "close_day": "2026-12-11", "simulated": False, "state": "current"}
    row.update(kw)
    return row


def _largest(text: dict) -> list[str]:
    return [b for b in text["bullets"] if "largest move" in b]


def test_mixed_units_rank_on_the_move_relative_to_the_previous_close():
    # Raw numbers would name NBP (0.20 > 0.15 > 0.10), across three units.
    # Relative to the previous close: TTF 0.10 / 29.90 = 0.334%, NBP 0.20 / 79.80 = 0.251%,
    # HH 0.15 / 2.85 = 5.263%. HH moved most, and its move stays in USD/MMBtu.
    rows = [_row("TTF", 30.00, "EUR/MWh", 0.10), _row("NBP", 80.00, "GBp/th", 0.20),
            _row("HH", 3.00, "USD/MMBtu", 0.15)]
    text = rules.prices(rows, period_label=None)
    assert _largest(text) == [
        "The largest move relative to the previous close was HH, up 0.15 USD/MMBtu (5.26%) "
        "on the day."
    ]


def test_mixed_units_over_a_period_name_the_close_before_the_period():
    # TTF 1.20 / 30.20 = 3.97%; NBP 2.50 / 87.00 = 2.87% (raw numbers would name NBP).
    rows = [_row("TTF", 31.40, "EUR/MWh", None, period_change=1.2),
            _row("NBP", 84.50, "GBp/th", None, period_change=-2.5)]
    text = rules.prices(rows, period_label="the week")
    assert _largest(text) == [
        "The largest move relative to the close before the week was TTF, up 1.20 EUR/MWh "
        "(3.97%) over the week."
    ]


def test_one_unit_keeps_the_plain_ranking_in_that_unit():
    # Same unit: the raw move is comparable as it is, and the sentence is unchanged.
    rows = [_row("TTF", 30.00, "EUR/MWh", 0.10), _row("THE", 31.00, "EUR/MWh", -0.25)]
    text = rules.prices(rows, period_label=None)
    assert _largest(text) == ["The largest move was THE, down 0.25 EUR/MWh on the day."]


def test_no_hub_is_named_when_a_starting_close_gives_no_ratio():
    # A starting close of 0 (or below) has no relative move: naming a hub would rank it unfairly.
    rows = [_row("TTF", 30.00, "EUR/MWh", 0.10), _row("NBP", 0.50, "GBp/th", 0.50)]
    text = rules.prices(rows, period_label=None)
    assert _largest(text) == []


def test_the_ranking_is_exact_on_the_shown_figures():
    # 0.30 / 29.70 and 0.10 / 9.90 are both exactly 1/99: a tie keeps the table's order (TTF).
    # In binary floats 0.3 / (30.0 - 0.3) is smaller than 0.1 / (10.0 - 0.1), which would name
    # NBP on a rounding error.
    assert 0.3 / (30.0 - 0.3) < 0.1 / (10.0 - 0.1)
    rows = [_row("TTF", 30.00, "EUR/MWh", 0.30), _row("NBP", 10.00, "GBp/th", 0.10)]
    text = rules.prices(rows, period_label=None)
    assert _largest(text) == [
        "The largest move relative to the previous close was TTF, up 0.30 EUR/MWh (1.01%) "
        "on the day."
    ]
