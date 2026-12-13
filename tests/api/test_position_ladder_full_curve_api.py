"""The ladder route runs the VaR method it states (review 2026-12-03, section 8 test 6).

A calendar-spread book (long one month, short the next at one hub) with more than 260 days of
closes of each month's own contract gets full-curve FHS VaR (``var_method`` is
``fhs_full_curve_ewma``, method note ``var_full_curve``); the same book without that history
gets the flat-hub method, which refuses offsetting months, and the response names why the
curve method did not run (``var_method_fallback``). The day is pinned (``tests/support/clock``).
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.routes.public import portfolio as portfolio_route
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import MarketObservationRecord, ScreenOrderObservationRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from tests.support.clock import freeze_module_clock

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
JAN, FEB, MAR = (datetime(2027, m, 1, 5, 0, tzinfo=UTC) for m in (1, 2, 3))


def _business_days(last: date, count: int) -> list[date]:
    days: list[date] = []
    day = last
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    return sorted(days)


def _order(order_id: str, side: str, start: datetime, end: datetime):
    return ScreenOrderObservationRecord(
        order_observation_id=order_id,
        provider_id="ICE_OCM",
        venue="ICE",
        account_label="desk",
        external_order_id=order_id,
        side=side,
        order_type="LIMIT",
        hub="TTF",
        product="month",
        contract_code=f"TTF-{order_id}",
        delivery_start_utc=start,
        delivery_end_utc=end,
        price=30.0,
        currency="EUR",
        unit="EUR/MWh",
        quantity_mwh=31_000,
        filled_quantity_mwh=31_000,
        remaining_quantity_mwh=0,
        status="FILLED",
        observed_at_utc=NOW - timedelta(days=1),
        source_system="fixture-runtime",
        source_reference=f"fixture:{order_id}",
        linked_strategy_id="spread-book",
        linked_resource_id=None,
        research_only=True,
        human_review_required=True,
    )


def _close(obs_id, day, price, *, product, tenor, start, end) -> MarketObservationRecord:
    return MarketObservationRecord(
        observation_id=obs_id,
        market_venue="ICE",
        product=product,
        price=price,
        unit="EUR/MWh",
        currency="EUR",
        period_start_utc=start,
        period_end_utc=end,
        observed_at_utc=datetime(day.year, day.month, day.day, 18, tzinfo=UTC),
        source_system="ICE_OCM",
        source_reference=obs_id,
        freshness="end_of_day",
        quality_score=1.0,
        research_only=True,
        metadata_json={"hub": "TTF", "tenor": tenor, "settlement": True},
    )


def _client(tmp_path, monkeypatch, *, tenor_history: bool) -> TestClient:
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'spread.sqlite').as_posix()}"
    engine = create_engine(database_url, future=True)
    Base.metadata.create_all(engine)
    rng = random.Random(42)
    with Session(engine) as session:
        owner = create_identity_principal(
            session, name="spread-owner", display_name="Spread", role="ANALYST", data_scopes=["*"]
        )
        _, bearer = create_identity_api_key(
            session, owner.principal_id, display_name="spread", scopes=["*"]
        )
        # The calendar spread: long TTF Jan-27, short TTF Feb-27, 31,000 MWh each.
        session.add(_order("long-jan", "BUY", JAN, FEB))
        session.add(_order("short-feb", "SELL", FEB, MAR))
        if tenor_history:
            # 270 business days of settlements of each month's own contract (invented values).
            jan_price, spread = 30.0, 1.2
            for index, day in enumerate(_business_days(date(2026, 12, 2), 270)):
                jan_price += rng.gauss(0.0, 0.8)
                spread += rng.gauss(0.0, 0.25)
                session.add(_close(f"jan-{index}", day, round(jan_price, 3), product="TTF Jan-27",
                                   tenor="jan-27", start=JAN, end=FEB))
                session.add(_close(f"feb-{index}", day, round(jan_price + spread, 3),
                                   product="TTF Feb-27", tenor="feb-27", start=FEB, end=MAR))
        else:
            # Only a rolling month-ahead series (the hub series): no history of Feb-27.
            price = 30.0
            for index, day in enumerate(_business_days(date(2026, 12, 2), 30)):
                price += rng.gauss(0.0, 0.8)
                start = JAN if day.month == 12 else datetime(2026, 12, 1, 5, tzinfo=UTC)
                end = (start + timedelta(days=32)).replace(day=1)
                session.add(_close(f"ma-{index}", day, round(price, 3), product="TTF month-ahead",
                                   tenor="month-ahead", start=start, end=end))
        session.commit()
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", database_url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DEMO_MARKS", raising=False)
    freeze_module_clock(monkeypatch, portfolio_route, NOW)
    from eurogas_nexus.api.app import create_app

    return TestClient(
        create_app(),
        headers={"X-Eurogas-Identity": bearer, "X-Eurogas-Api-Key": "test-public-api-token"},
    )


def _ladder(client: TestClient) -> tuple[dict, list[str]]:
    response = client.get("/api/portfolio/position-ladder?months=3")
    assert response.status_code == 200, response.text
    body = response.json()
    return body["data"], body["meta"]["warnings"]


def test_calendar_spread_with_tenor_history_gets_full_curve_var(tmp_path, monkeypatch):
    data, warnings = _ladder(_client(tmp_path, monkeypatch, tenor_history=True))
    months = {(row["hub"], row["month"]): row for row in data["rows"]}
    assert months[("TTF", "2027-01")]["price_exposure_mwh"] == 31_000.0
    assert months[("TTF", "2027-02")]["price_exposure_mwh"] == -31_000.0
    assert data["offsetting_hubs"] == ["TTF"]
    assert data["var_method"] == "fhs_full_curve_ewma"
    assert data["var_method_fallback"] is None
    assert data["var_observations"] == 269
    assert data["var_95_1d"] is not None and data["var_95_1d"] > 0
    assert data["cvar_975_1d"] >= data["var_95_1d"]
    assert set(data["component_cvar_975_by_hub"]) == {"TTF"}
    assert not any("offsetting delivery months" in w for w in warnings)
    note = data["methods"]["var_95_1d"]
    assert note["key"] == "var_full_curve"
    assert note["params"]["observations"] == 269
    assert note["inputs_as_of"]["closes_to"] == "2026-12-02"


def test_spread_without_tenor_history_names_the_flat_method_and_why(tmp_path, monkeypatch):
    data, warnings = _ladder(_client(tmp_path, monkeypatch, tenor_history=False))
    assert data["offsetting_hubs"] == ["TTF"]
    assert data["var_95_1d"] is None
    assert data["var_method"] == "hs_flat_hub"
    fallback = data["var_method_fallback"]
    assert fallback["attempted"] == "fhs_full_curve_ewma"
    assert fallback["reason"] == "tenor_history_missing"
    assert "TTF:2027-02" in fallback["hub_months"]
    assert any(n["code"] == "VAR_OFFSETTING_MONTHS" for n in data["notes"])
    assert any(w.startswith("Full-curve VaR not computed (no close history") for w in warnings)
    assert data["methods"]["var_95_1d"]["key"] == "var_proxy"


@pytest.mark.parametrize("months", [1, 3, 36])
def test_the_curve_read_is_bounded_to_the_months_held(tmp_path, monkeypatch, months):
    """Only the contracts delivering a month the book holds in the horizon are read."""

    from eurogas_nexus.application.projections import daily_closes

    client = _client(tmp_path, monkeypatch, tenor_history=True)
    seen: list[tuple] = []
    # The curve read is the shared close read in its narrow row shape (``curve_close_rows``);
    # ``_daily_rows`` is the dict shape every other read takes.
    original, original_dicts = daily_closes._curve_close_rows, daily_closes._daily_rows
    start = daily_closes.CURVE_CLOSE_FIELDS.index("period_start_utc")

    def spy(who, date_from, date_to, delivery_months):
        rows = original(who, date_from, date_to, delivery_months)
        seen.append((delivery_months, {row[start].month for row in rows}, len(rows)))
        return rows

    def dict_spy(who, date_from=None, date_to=None, tenors=None, delivery_months=None):
        rows = original_dicts(who, date_from, date_to, tenors, delivery_months=delivery_months)
        seen.append((delivery_months, {row["period_start_utc"].month for row in rows}, len(rows)))
        return rows

    monkeypatch.setattr(daily_closes, "_curve_close_rows", spy)
    monkeypatch.setattr(daily_closes, "_daily_rows", dict_spy)
    response = client.get(f"/api/portfolio/position-ladder?months={months}")
    assert response.status_code == 200, response.text
    curve_reads = [item for item in seen if item[0]]
    if months == 1:
        # December only: the book holds nothing in it, so nothing is read for the curve.
        assert curve_reads == []
        return
    assert len(curve_reads) == 1
    delivery, read_months, count = curve_reads[0]
    assert delivery == (date(2027, 1, 1), date(2027, 2, 1))
    assert read_months == {1, 2} and count == 2 * 270
