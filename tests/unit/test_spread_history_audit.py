"""The spread lab's money per display unit is right for every unit the lab converts legs to.

P&L = spread (display unit) x money per MWh for one display unit x MWh. A display unit per volume
must be turned into money per MWh with the heating value the legs were converted with (the desk's
assumed 11 kWh/m3), not read as if it were per MWh. Invented values.
"""

from __future__ import annotations

import pytest

from eurogas_nexus.application.spread_history import _money_per_unit
from eurogas_quant.market.units import DESK_ASSUMED_GCV_KWH_PER_M3

THERMS_PER_MWH = 34.12141633127942


@pytest.mark.parametrize(
    ("display", "factor", "currency"),
    [
        ("EUR/MWh", 1.0, "EUR"),
        ("GBP/MWh", 1.0, "GBP"),
        ("p/th", THERMS_PER_MWH / 100.0, "GBP"),
        ("USD/MMBtu", THERMS_PER_MWH / 10.0, "USD"),
        ("EUR/GJ", 3.6, "EUR"),
        # 1 EUR/m3 at 11 kWh/m3 is 1 / 0.011 EUR/MWh.
        ("EUR/m3", 1000.0 / DESK_ASSUMED_GCV_KWH_PER_M3, "EUR"),
        ("EUR/mcm", 1000.0 / DESK_ASSUMED_GCV_KWH_PER_M3 / 1e6, "EUR"),
    ],
)
def test_money_per_mwh_for_one_display_unit(display: str, factor: float, currency: str) -> None:
    got_factor, got_currency = _money_per_unit(display)
    assert got_factor == pytest.approx(factor, rel=1e-12)
    assert got_currency == currency


def test_an_unknown_unit_keeps_the_display_unit() -> None:
    assert _money_per_unit("MWh") == (1.0, "MWh")
