"""Cycle 7 regression tests: tariff flow units, rolling Curve VaR pillars, VaR/stop-loss
mandate limits, and batched revision-safe observation pre-fetching.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from eurogas_nexus.application.route_tariff_cost import (
    MARGINAL_PRODUCT,
    RouteCost,
    RouteLeg,
    flow_charges,
    marginal_product,
)
from eurogas_nexus.db.models import ObservationRevisionRecord, StorageObservationRecord
from eurogas_nexus.db.repositories.public_ingestion_upsert import (
    GIE_REVISABLE_FIELDS,
    GieStaleRevisionError,
    RevisionPolicy,
    upsert_revision_safe_observation_rows,
)
from eurogas_nexus.domain.market.fx_forward import Delivery
from eurogas_nexus.domain.risk.limits import (
    MANDATE_DAILY_LOSS_OVER,
    MANDATE_VAR_OVER,
    Mandate,
    mandate_usage,
)


def _route_for_point(point_key: str = "ITP-BACTON", tso: str = "National Gas") -> RouteCost:
    leg = RouteLeg(
        point_key=point_key,
        point_name="Bacton",
        tso=tso,
        direction="exit",
        role="exit",
        value=0.5,
        currency="EUR",
        status="FINAL",
    )
    return RouteCost(
        from_hub="NBP",
        to_hub="TTF",
        proven=True,
        legs=(leg,),
    )


def test_marginal_product_supports_quarterly_cam_product() -> None:
    assert MARGINAL_PRODUCT["quarter"] == "QUARTERLY"
    assert (
        marginal_product(
            Delivery(first=date(2027, 1, 1), last=date(2027, 3, 31), kind="quarter", label="Q1-27")
        )
        == "QUARTERLY"
    )
    assert (
        marginal_product(
            Delivery(first=date(2027, 1, 1), last=date(2027, 1, 31), kind="month", label="Jan-27")
        )
        == "MONTHLY"
    )
    assert (
        marginal_product(
            Delivery(
                first=date(2027, 1, 2), last=date(2027, 1, 2), kind="day_ahead", label="DA"
            )
        )
        == "DAILY"
    )


def test_flow_charges_converts_uk_pence_per_kwh_pence_per_therm_and_eur_cents() -> None:
    route = _route_for_point()
    fx = {"GBP": 1.2}
    rows = [
        {
            "capacity_product": "COMMODITY",
            "point_id": "ITP-BACTON",
            "direction": "exit",
            "tso": "National Gas",
            "unit": "p/kWh",
            "tariff_value": 0.05,  # 0.05 p/kWh = £0.50/MWh = €0.60/MWh at 1.2
        },
        {
            "capacity_product": "COMMODITY",
            "point_id": "ITP-BACTON",
            "direction": "exit",
            "tso": "National Gas",
            "unit": "p/th",
            "tariff_value": 1.0,  # 1 p/th = £0.01/0.029307107 MWh * 1.2
        },
        {
            "capacity_product": "COMMODITY",
            "point_id": "ITP-BACTON",
            "direction": "exit",
            "tso": "National Gas",
            "unit": "ct/kWh",
            "tariff_value": 0.02,  # 0.02 ct/kWh = €0.20/MWh
        },
        {
            "capacity_product": "FUEL",
            "point_id": "ITP-BACTON",
            "direction": "exit",
            "tso": "National Gas",
            "unit": "%",
            "tariff_value": 0.5,
        },
    ]

    commodity, fuel_pct, fuel_cost, issues = flow_charges(
        route,
        rows,
        date(2026, 12, 7),
        fx=fx,
        reporting_currency="EUR",
        gas_price=40.0,
    )

    expected = 0.05 * 10.0 * 1.2 + (1.0 * 0.01 / 0.029307107) * 1.2 + 0.02 * 10.0
    assert commodity is not None
    assert commodity == pytest.approx(expected, rel=1e-6)
    assert fuel_pct == pytest.approx(0.5)
    assert fuel_cost == pytest.approx(0.2)
    assert issues == ()


def test_mandate_usage_enforces_var_and_daily_stop_loss_limits() -> None:
    mandate = Mandate(
        mandate_id="m-ttf-risk",
        trader="demo.trader",
        display_name="TTF Risk Mandate",
        book_ids=("BOOK-TTF",),
        max_var_95_1d=250_000.0,
        max_daily_loss=100_000.0,
    )

    ok_usage = mandate_usage(
        mandate,
        [],
        today=date(2026, 12, 7),
        var_95_1d=120_000.0,
        daily_pnl=-25_000.0,
    )
    assert ok_usage.status == "ok"
    assert ok_usage.breaches == []
    assert ok_usage.as_row()["var_utilisation_pct"] == 48.0

    watch_usage = mandate_usage(
        mandate,
        [],
        today=date(2026, 12, 7),
        var_95_1d=210_000.0,
        daily_pnl=-10_000.0,
    )
    assert watch_usage.status == "watch"
    assert watch_usage.breaches == []

    breach_usage = mandate_usage(
        mandate,
        [],
        today=date(2026, 12, 7),
        var_95_1d=310_000.0,
        daily_pnl=-150_000.0,
    )
    assert breach_usage.status == "breach"
    codes = {item.code for item in breach_usage.breach_notes}
    assert codes == {MANDATE_VAR_OVER, MANDATE_DAILY_LOSS_OVER}


def test_curve_var_maps_in_delivery_tenor_to_front_pillar_when_enabled() -> None:
    pytest.importorskip("numpy")
    from eurogas_nexus.domain.risk.curve_var import (
        CURVE_REFUSAL_STALE,
        CurveExposure,
        compute_full_curve_var,
    )

    as_of = date(2026, 12, 7)
    start = as_of - timedelta(days=60)
    days = [
        start + timedelta(days=i)
        for i in range(61)
        if (start + timedelta(days=i)).weekday() < 5
    ]
    # Dec-26 is in delivery (stopped trading Nov 30); Jan-27 & Feb-27 trade through Dec 7.
    dec_series = {d: 35.0 + 0.1 * idx for idx, d in enumerate(days) if d <= date(2026, 11, 30)}
    jan_series = {
        d: 36.0 + 0.4 * ((idx % 5) - 2) + 0.05 * idx for idx, d in enumerate(days)
    }
    feb_series = {
        d: 36.5 + 0.35 * ((idx % 5) - 2) + 0.04 * idx for idx, d in enumerate(days)
    }
    closes = {
        ("TTF", "2026-12"): dec_series,
        ("TTF", "2027-01"): jan_series,
        ("TTF", "2027-02"): feb_series,
    }
    exposures = [
        CurveExposure(hub="TTF", month="2026-12", mwh=10_000.0),
        CurveExposure(hub="TTF", month="2027-02", mwh=-5_000.0),
    ]

    strict = compute_full_curve_var(
        exposures,
        closes,
        min_observations=20,
        as_of=as_of,
    )
    assert strict.refusal == CURVE_REFUSAL_STALE
    assert strict.var_95_1d is None

    mapped = compute_full_curve_var(
        exposures,
        closes,
        min_observations=20,
        as_of=as_of,
        map_in_delivery_to_front=True,
    )
    assert mapped.refusal is None
    assert mapped.var_95_1d is not None and mapped.var_95_1d > 0.0
    assert mapped.mapped_pillars == (("TTF:2026-12", "TTF:2027-01"),)
    assert mapped.as_dict()["mapped_pillars"] == [{"from": "TTF:2026-12", "to": "TTF:2027-01"}]


def _storage_row(idx: int, *, fill_pct: float = 60.0, observed_hour: int = 6) -> dict:
    return {
        "observation_id": f"gie-agsi-EU-2026-10-{idx:03d}",
        "source_dataset": "AGSI",
        "facility_id": "EU",
        "facility_name": "EU",
        "country": "EU",
        "inventory_twh": 650.0 + idx * 0.1,
        "working_capacity_twh": 1100.0,
        "fill_pct": fill_pct,
        "injection_twh_d": 0.002,
        "withdrawal_twh_d": 0.001,
        "period_start_utc": datetime(2026, 10, 1, tzinfo=UTC),
        "period_end_utc": datetime(2026, 10, 2, tzinfo=UTC),
        "observed_at_utc": datetime(2026, 10, 2, observed_hour, tzinfo=UTC),
        "source_system": "GIE",
        "source_reference": "gie-agsi-api",
        "source_record_id": f"EU-2026-10-{idx:03d}",
        "freshness": "live",
        "research_only": True,
        "metadata_json": {},
    }


def test_revision_safe_upsert_batches_prefetch_and_preserves_revision_semantics() -> None:
    engine = create_engine("sqlite://")
    StorageObservationRecord.__table__.create(engine)
    ObservationRevisionRecord.__table__.create(engine)

    policy = RevisionPolicy(revisable_fields=GIE_REVISABLE_FIELDS["storage_observations"])
    initial_rows = [_storage_row(i) for i in range(60)]

    with Session(engine) as session:
        first = upsert_revision_safe_observation_rows(
            session, StorageObservationRecord, initial_rows, revisions=policy
        )
        session.commit()
        assert first == {"inserted": 60, "updated": 0, "unchanged": 0, "revised": 0}

        # Steady-state re-ingestion of 60 unchanged rows must execute 1 batched SELECT,
        # not 60 per-row SELECTs.
        select_count = 0

        @event.listens_for(engine, "before_cursor_execute")
        def _count_selects(_conn, _cursor, statement, _params, _ctx, _many):
            nonlocal select_count
            if statement.lstrip().upper().startswith("SELECT"):
                select_count += 1

        try:
            second = upsert_revision_safe_observation_rows(
                session, StorageObservationRecord, initial_rows, revisions=policy
            )
            session.commit()
        finally:
            event.remove(engine, "before_cursor_execute", _count_selects)

        assert second == {"inserted": 0, "updated": 0, "unchanged": 60, "revised": 0}
        assert select_count == 1

        # One revised row (newer timestamp) + 59 unchanged rows -> 1 revision recorded.
        revised_rows = list(initial_rows)
        revised_rows[10] = _storage_row(10, fill_pct=61.5, observed_hour=9)
        third = upsert_revision_safe_observation_rows(
            session, StorageObservationRecord, revised_rows, revisions=policy
        )
        session.commit()
        assert third == {"inserted": 0, "updated": 1, "unchanged": 59, "revised": 1}
        assert session.query(ObservationRevisionRecord).count() == 1

        # Stale revision (same/older timestamp) is refused.
        stale_rows = list(revised_rows)
        stale_rows[10] = _storage_row(10, fill_pct=62.0, observed_hour=8)
        with pytest.raises(GieStaleRevisionError):
            upsert_revision_safe_observation_rows(
                session, StorageObservationRecord, stale_rows, revisions=policy
            )
        session.rollback()

        # Duplicate natural key inside a batch is refused upfront.
        with pytest.raises(ValueError, match="repeats natural key"):
            upsert_revision_safe_observation_rows(
                session,
                StorageObservationRecord,
                [initial_rows[0], initial_rows[0]],
                revisions=policy,
            )


def test_public_prices_store_latest_quotes_deletes_and_reinserts_on_timestamp_change() -> None:
    """Moving a latest quote across a TimescaleDB chunk boundary must DELETE+INSERT, not UPDATE."""

    from eurogas_nexus.application.public_prices import _store_latest_quotes
    from eurogas_nexus.db.models import MarketObservationRecord, MarketQuoteRecord
    from eurogas_nexus.domain.publications.public_prices import DAY_AHEAD, PricePoint

    engine = create_engine("sqlite://")
    MarketQuoteRecord.__table__.create(engine)
    MarketObservationRecord.__table__.create(engine)

    day1 = PricePoint(
        series="mibgas:pvb-da",
        hub="PVB",
        tenor=DAY_AHEAD,
        kind="daily_price",
        name="MIBGAS daily price",
        day=date(2026, 12, 6),
        delivery_start=date(2026, 12, 7),
        delivery_end=date(2026, 12, 8),
        value=84.62,
        unit="EUR/MWh",
        status="final",
    )
    day2 = PricePoint(
        series="mibgas:pvb-da",
        hub="PVB",
        tenor=DAY_AHEAD,
        kind="daily_price",
        name="MIBGAS daily price",
        day=date(2026, 12, 7),
        delivery_start=date(2026, 12, 8),
        delivery_end=date(2026, 12, 9),
        value=75.39,
        unit="EUR/MWh",
        status="final",
    )

    with Session(engine) as session:
        _store_latest_quotes(
            session,
            [day1],
            family="MIBGAS",
            publication_id="mibgas-prices",
            publisher="MIBGAS",
            consent_publisher=None,
            document_url="https://example.invalid/mibgas.csv",
            now=datetime(2026, 12, 7, 1, 0, tzinfo=UTC),
        )
        session.commit()

        statements: list[str] = []

        @event.listens_for(engine, "before_cursor_execute")
        def _record_sql(_conn, _cursor, statement, _params, _ctx, _many):
            statements.append(statement.lstrip().upper())

        try:
            _store_latest_quotes(
                session,
                [day2],
                family="MIBGAS",
                publication_id="mibgas-prices",
                publisher="MIBGAS",
                consent_publisher=None,
                document_url="https://example.invalid/mibgas.csv",
                now=datetime(2026, 12, 8, 1, 0, tzinfo=UTC),
            )
            session.commit()
        finally:
            event.remove(engine, "before_cursor_execute", _record_sql)

        assert any(s.startswith("DELETE FROM MARKET_QUOTES") for s in statements)
        assert any(s.startswith("INSERT INTO MARKET_QUOTES") for s in statements)
        assert not any(s.startswith("UPDATE MARKET_QUOTES") for s in statements)
        row = session.get(MarketQuoteRecord, "pub:mibgas:pvb-da")
        assert row is not None
        assert row.last_price == pytest.approx(75.39)
        assert row.source_record_id == "2026-12-07"
