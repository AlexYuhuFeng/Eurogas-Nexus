"""Hub lists the daily report and surveillance use (engine review 2026-12-03, section 9).

* The report's one spread to TTF is taken in registry order from every active EUR/MWh hub;
  the old hand list left out CEGH and PVB.
* Norway has no hub: the report's REMIT zone map and surveillance read one list of the markets
  its gas lands in. The report's copy lacked PEG, where Franpipe lands at Dunkerque.
"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from eurogas_nexus.application.reports.derive import derive_prices
from eurogas_nexus.application.reports.sections import LANDING_TERMINALS, zone_hubs
from eurogas_nexus.application.surveillance import NORWAY_LANDING_HUBS, hubs_for_zone

END = date(2026, 11, 30)


def _hub(code: str, close: float) -> dict:
    days = [END - timedelta(days=i) for i in range(40)]
    return {
        "hub": code, "product": "Jan-27", "unit": "EUR/MWh", "close": close, "close_day": END,
        "series": {d: close for d in days}, "contract": {d: "2027-01" for d in days},
        "day_change": 0.0, "state": "current", "simulated": False, "year_ago": None,
    }


def _spreads(*hubs: dict) -> list[tuple[str, float]]:
    result = SimpleNamespace(simulated=False, raw={"hubs": list(hubs)})
    plan = SimpleNamespace(kind="daily", hubs=(), currency=None, energy_unit=None)
    derive_prices(result, SimpleNamespace(end=END, plan=plan, period_label=None))
    return [(f["key"], f["value"]) for f in result.facts if f["key"].startswith("spread.")]


def test_a_cegh_close_now_gives_its_spread_to_ttf() -> None:
    # Before: no spread at all, CEGH and PVB were not on the list.
    assert _spreads(_hub("TTF", 30.0), _hub("CEGH", 32.5), _hub("PVB", 31.25)) == [
        ("spread.CEGH-TTF", 2.5)
    ]
    assert _spreads(_hub("TTF", 30.0), _hub("PVB", 31.25)) == [("spread.PVB-TTF", 1.25)]


def test_the_first_hubs_keep_their_place_ahead_of_cegh_and_pvb() -> None:
    assert _spreads(_hub("TTF", 30.0), _hub("CEGH", 32.5), _hub("THE", 30.75)) == [
        ("spread.THE-TTF", 0.75)
    ]
    assert _spreads(_hub("TTF", 30.0), _hub("CEGH", 32.5), _hub("PSV", 32.0)) == [
        ("spread.PSV-TTF", 2.0)
    ]


def test_norway_lands_in_the_same_markets_for_the_report_and_surveillance() -> None:
    assert "dunkerque" in LANDING_TERMINALS  # Franpipe's landing point, in France (PEG)
    assert "PEG" in NORWAY_LANDING_HUBS
    assert zone_hubs("NO") == list(NORWAY_LANDING_HUBS)
    assert zone_hubs("NORWAY") == list(NORWAY_LANDING_HUBS)
    assert hubs_for_zone("NO") == set(NORWAY_LANDING_HUBS)


def test_the_market_scan_prices_every_active_hub_etf_included() -> None:
    from eurogas_nexus.domain.opportunities.market_scan import SCAN_HUBS
    from eurogas_quant.ontology.markets import european_gas_hubs

    assert "ETF" in SCAN_HUBS
    assert SCAN_HUBS == european_gas_hubs()
