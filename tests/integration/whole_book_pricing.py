"""Whole-book scenarios set on the month's price for the gas days after tomorrow.

Until 2026-12-13 the planner priced a gas day with no quote of its own at its month's price.
The scenarios below (take-or-pay room, financing, hedges, outages, cargo slots) were set on
that economics: every later gas day of the seeded desk at one price. Since then such a day is
priced from the weekend or balance-of-month strip that delivers it (owner, 2026-12-13;
``tests/integration/test_whole_book_strip_prices.py``), which the seeded desk quotes. A
scenario whose subject is not the price keeps its economics with :func:`month_priced`: the
strip read finds nothing held, so the later gas days are planned at the month, as before.
"""

from __future__ import annotations

import pytest

from eurogas_nexus.application.valuation_snapshot import LiveSnapshotReader
from eurogas_nexus.domain.valuation.snapshot import InputKind, missing


def _no_strip(self, key, hub, day, side):
    return missing(key, InputKind.PRICE, f"{hub} strip for {day.isoformat()} {side}")


@pytest.fixture()
def month_priced(monkeypatch):
    """The whole-book run reads no strip: a gas day with no quote of its own is at its month."""

    monkeypatch.setattr(LiveSnapshotReader, "_load_strip_price", _no_strip)
