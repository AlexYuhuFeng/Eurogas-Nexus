"""A held Henry Hub forward enters the cargo chain in its native quote, USD/MMBtu.

The valuation snapshot states every price per MWh (``reader.price``, P-08); the FOB chain prices
``slope x HH + fee`` in USD/MMBtu. A licensed HH forward quoted 3.40/3.60 USD/MMBtu is 3.50
USD/MMBtu at mid, which the snapshot holds as 3.50 x 3.41214163 = 11.9424957159 USD/MWh. Before
this fix the chain read 11.94 as USD/MMBtu: the HH leg 3.41 times too high and the HH-TTF
delivered comparison wrong by the same factor. Invented values only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import MarketQuoteRecord
from tests.integration.test_lng_cargo_economics_api import _h, _route
from tests.integration.test_lng_cargo_economics_api import store as store
from tests.support.clock import freeze_module_clock

#: The instant the snapshot is read at (fixtures are seeded from it, not from the wall clock).
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
PRICING_MONTH = "2027-02"


def _hh_quote(bid: float, ask: float, *, unit: str = "USD/MMBtu", currency: str = "USD",
              observed: datetime = NOW - timedelta(minutes=5), month: str = PRICING_MONTH,
              quote_id: str = "hh-fwd") -> MarketQuoteRecord:
    first = datetime(int(month[:4]), int(month[5:7]), 1, tzinfo=UTC)
    after = (first + timedelta(days=32)).replace(day=1)
    return MarketQuoteRecord(
        quote_id=quote_id, source_system="Vendor_HH", venue="Invented", instrument_id="HH-FWD",
        hub="HH", product="month", delivery_start_utc=first, delivery_end_utc=after,
        bid_price=bid, ask_price=ask, currency=currency, unit=unit,
        observed_at_utc=observed, received_at_utc=observed, source_reference="test",
        freshness="realtime", quality_score=0.9, simulated=False,
    )


@pytest.fixture
def session(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'hh.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from eurogas_nexus.application import lng_cargo_economics

    freeze_module_clock(monkeypatch, lng_cargo_economics, NOW)
    with Session(engine) as db:
        yield db


def _caller():
    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.security.identity import AuthenticatedPrincipal

    return Caller(AuthenticatedPrincipal(
        principal_id="hh-test", name="hh-test", principal_type="USER", role="ANALYST",
        status="ACTIVE", data_scopes=("*",), roles=("ANALYST",)))


def _hh(db):
    from eurogas_nexus.application import lng_cargo_economics as cargo
    from eurogas_nexus.application.valuation_snapshot import open_valuation_snapshot

    reader = open_valuation_snapshot(db, caller=_caller(), as_of_utc=NOW, demo_desk=False)
    return reader.price("HH", cargo._month(PRICING_MONTH)), cargo._hh(
        db, reader, PRICING_MONTH, None)


def test_a_held_hh_forward_is_read_in_usd_per_mmbtu(session):
    session.add(_hh_quote(3.40, 3.60))
    session.commit()
    snapshot, hh = _hh(session)
    # The snapshot's one price is per MWh (3.50 x 3.4121416331 = 11.9424957159 USD/MWh) ...
    assert (snapshot.unit, snapshot.value) == ("USD/MWh", Decimal("11.9424957159"))
    # ... and the chain reads Henry Hub in its native quote: 3.50 USD/MMBtu, not 11.94.
    assert hh.held and hh.value == Decimal("3.5000000000")
    assert "spot proxy" not in hh.source


def test_a_hh_forward_held_in_another_currency_is_refused_not_read_as_usd(session):
    # 30.00 EUR/MWh is not a Henry Hub price in USD/MMBtu; no FX is invented to make it one.
    session.add(_hh_quote(29.0, 31.0, unit="EUR/MWh", currency="EUR"))
    session.commit()
    snapshot, hh = _hh(session)
    assert snapshot.held and snapshot.unit == "EUR/MWh"
    assert not hh.held
    assert "EUR/MWh" in hh.source and "no FX" in hh.source


# ------------------------------------------------------------------ end to end (CP-12 store)


def test_the_fob_cost_uses_the_hh_forward_in_its_native_quote(store):  # noqa: F811
    """The CP-12 case: 3.50 USD/MMBtu as a forward gives the cost the 3.50 spot proxy gives.

    ``tests/integration/test_lng_cargo_economics_api.py`` prices the US Gulf cargo at 7.0408
    USD/MMBtu with Henry Hub 3.50 (the EIA spot proxy). A forward of the same 3.50 must give the
    same cost. Read as 11.9425 "USD/MMBtu" it gave 16.9346: the 8.4425 excess times the slope
    1.15, spread over the cargo left after boil-off, with the ballast fuel and the insurance the
    chain prices off the FOB price.
    """

    from eurogas_nexus.api.app import create_app
    from eurogas_nexus.core.config import Settings
    from eurogas_nexus.db.repositories import identity as identity_repository

    engine, bearers, arrival = store
    with Session(engine) as db:
        db.add(_hh_quote(3.40, 3.60, observed=datetime.now(UTC) - timedelta(minutes=5),
                         month=arrival))
        # A reader entitled to the vendor's HH feed (the store's viewer holds public data only).
        row = identity_repository.create_identity_principal(
            db, name="c-hh", display_name="c-hh", role="VIEWER", data_scopes=["*"])
        _key, bearers["c-hh"] = identity_repository.create_identity_api_key(
            db, row.principal_id, scopes=["*"])
        db.commit()
    client = TestClient(create_app(Settings(api_profile="release")))
    _route(client, bearers, "sabine-rotterdam", {
        "load_port": "Sabine Pass", "discharge_port": "Rotterdam",
        "discharge_terminal_id": "gate", "routing": "direct", "distance_nm": 4900,
        "source": "synthetic test distance",
    })
    body = {"arrival_month": arrival, "cargoes": [
        {"cargo_id": "us", "term": "FOB", "route_id": "sabine-rotterdam",
         "pricing_month": arrival}]}
    response = client.post("/api/lng/cargo-economics", json=body, headers=_h(bearers["c-hh"]))
    assert response.status_code == 200, response.text
    us = response.json()["data"]["cargoes"][0]
    hh = next(leg for leg in us["legs"] if leg["key"] == "hh")
    assert hh["unit"] == "USD/MMBtu"
    assert float(hh["amount"]) == pytest.approx(3.50, abs=1e-9)
    assert "spot proxy" not in hh["source"]
    assert us["cost_usd_mmbtu"] == pytest.approx(7.0408, abs=1e-4)
