"""The fictional demo desk: invented names, flagged prices, limits that tell a known story."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.core.config import demo_marks_allowed
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    CreditLineRecord,
    MarketObservationRecord,
    UpstreamResourceContractRecord,
)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"
REAL_FIRMS = ("centrica", "equinor", "rwe", "shell", "bp ", "uniper", "engie", "eni ", "orsted")


def _load():
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db


def test_limits_are_sized_from_the_book_into_ok_watch_and_breach(session):
    seed = _load()
    sizing = seed.seed(session, datetime(2026, 11, 7, 9, tzinfo=UTC))
    session.commit()

    utilisation = {cpty: row["net"] / row["limit"] for cpty, row in sizing.items()}
    assert utilisation["ALD"] < 0.75  # ok
    assert 0.75 <= utilisation["NVK"] <= 1.0  # watch
    assert utilisation["RHM"] > 1.0  # breach, with a stated cause
    assert "letter of credit" in sizing["RHM"]["why"]
    assert session.query(CreditLineRecord).count() == 3


def test_every_name_is_fictional_and_every_price_is_flagged(session):
    seed = _load()
    seed.seed(session, datetime(2026, 11, 7, 9, tzinfo=UTC))
    session.commit()

    names = [line.name.lower() for line in session.query(CreditLineRecord)]
    names += [c.contract_name.lower() for c in session.query(UpstreamResourceContractRecord)]
    for name in names:
        assert not any(firm in f"{name} " for firm in REAL_FIRMS), name
    prices = session.query(MarketObservationRecord).all()
    assert prices
    assert all(row.source_system.endswith("_Sim") for row in prices)
    assert all((row.metadata_json or {}).get("simulated") is True for row in prices)


def test_reseeding_replaces_the_demo_rows(session):
    seed = _load()
    now = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, now)
    session.commit()
    seed.seed(session, now)
    session.commit()
    assert session.query(CreditLineRecord).count() == 3
    # Three supply contracts, the cross-border position (TTF sold at NBP through BBL) and one
    # contract of each typed kind (an LNG master, a cargo under it, an upstream tender, a beach
    # supply contract).
    assert session.query(UpstreamResourceContractRecord).count() == 8


def test_the_clear_deletes_in_bounded_batches_and_only_the_simulated_rows(session):
    """The batched clear (SQLite: primary-key ranges) is bounded, logged and source-safe.

    A single DELETE of a feed-sized table outlives the pg8000 socket timeout; the batch is
    what keeps every statement short. Rows of another source are never touched.
    """

    from eurogas_nexus.db.models import MarketQuoteRecord

    seed = _load()
    now = datetime(2026, 11, 7, 9, tzinfo=UTC)

    def quote(quote_id: str, source: str) -> MarketQuoteRecord:
        return MarketQuoteRecord(
            quote_id=quote_id, source_system=source, venue="Demo", instrument_id="i",
            hub="TTF", product="day-ahead", delivery_start_utc=now, delivery_end_utc=now,
            bid_price=30.0, ask_price=30.1, currency="EUR", unit="EUR/MWh",
            observed_at_utc=now, received_at_utc=now, source_reference="test",
            freshness="live", quality_score=1.0, simulated=True,
        )

    session.add_all([quote(f"sim-{n}", seed.SOURCE) for n in range(23)])
    session.add_all([quote(f"real-{n}", "TEST_REAL") for n in range(4)])
    session.commit()

    lines: list[str] = []
    removed = seed._delete_in_batches(
        session, MarketQuoteRecord, MarketQuoteRecord.source_system == seed.SOURCE,
        batch_size=5, log=lines.append,
    )
    assert removed == 23
    assert session.query(MarketQuoteRecord).filter(
        MarketQuoteRecord.source_system == seed.SOURCE).count() == 0
    assert session.query(MarketQuoteRecord).filter(
        MarketQuoteRecord.source_system == "TEST_REAL").count() == 4
    # Five batches of five, five, five, five, three; each committed, then one summary line.
    assert len(lines) == 1 and "market_quotes" in lines[0] and "23 rows removed" in lines[0]

    # Idempotent: a second clear finds nothing and logs nothing.
    assert seed._delete_in_batches(
        session, MarketQuoteRecord, MarketQuoteRecord.source_system == seed.SOURCE,
        batch_size=5, log=lines.append,
    ) == 0
    assert len(lines) == 1


def test_the_seed_refuses_release_and_demo_marks_stay_off_by_default(monkeypatch, capsys):
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "release")
    assert _load().main() == 2
    assert "refused" in capsys.readouterr().err

    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    assert demo_marks_allowed() is False  # never in trial or release

    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "development")
    monkeypatch.delenv("EUROGAS_NEXUS_DEMO_MARKS")
    assert demo_marks_allowed() is False  # off unless asked for
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    assert demo_marks_allowed() is True


def test_market_around_the_book_is_simulated_and_fills_the_balance_and_map(session):
    from datetime import date

    from eurogas_nexus.application.map_situation import build_map_situation
    from eurogas_nexus.application.pipeline_supply import landed_supply
    from eurogas_nexus.db.models import FlowObservationRecord, ReferenceNode
    from eurogas_nexus.db.models.observation import (
        LngObservationRecord,
        StorageObservationRecord,
    )
    from eurogas_nexus.db.models.power import PowerObservationRecord

    now = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed = _load()
    seed.seed(session, now)
    session.commit()

    assert session.query(ReferenceNode).count() > 200  # the shipped reference network
    for model in (FlowObservationRecord, StorageObservationRecord, LngObservationRecord):
        rows = session.query(model).all()
        assert rows
        assert all(row.source_system == "DEMO_Sim" for row in rows)
        assert all((row.metadata_json or {}).get("simulated") is True for row in rows)
    power = session.query(PowerObservationRecord).all()
    assert power and all(row.source_system == "DEMO_Sim" for row in power)
    # No simulated power price: it could be read as a market price.
    assert not {row.metric for row in power} & {"day_ahead_price", "market_index_price"}

    supply = landed_supply(session, date(2025, 9, 1), as_of=now)
    assert len(supply.by_day) >= 395  # 400 gas days, every landing point every day
    assert supply.incomplete_days == []
    assert 3_000 < max(supply.by_day.values()) < 7_000  # GWh/d, a believable NWE landing

    payload = build_map_situation(session, now=now, entitled=lambda rows: list(rows))
    assert len(payload["flows"]) >= 20

    # Simulated market LNG vessels (Kpler_Sim) heading to NW Europe terminals, counted as such.
    vessels = [cargo for cargo in payload["cargoes"] if not cargo["own"]]
    assert len(vessels) == 5
    assert all(cargo["source_system"] == "Kpler_Sim" for cargo in vessels)
    assert payload["vessel_feed"]["market_cargoes"] == 5
    assert payload["vessel_feed"]["simulated"] == 5
    # Without the licensed-feed entitlement the sea stays empty and the map says why.
    unentitled = build_map_situation(
        session,
        now=now,
        entitled=lambda rows: [row for row in rows if not row["source_system"].startswith("Kpler")],
        vessel_feed_entitled=False,
    )
    assert unentitled["vessel_feed"] == {
        "entitled": False,
        "market_cargoes": 0,
        "simulated": 0,
        "families": ["Kpler"],
    }


def test_simulated_vessels_step_aside_for_a_real_vessel_feed(session):
    from eurogas_nexus.db.models.lng_positions import LngCargoRecord

    seed = _load()
    now = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, now)
    session.commit()
    real = LngCargoRecord(
        cargo_id="kpler-1",
        vessel_name="Real vessel",
        status="laden",
        load_port="Port",
        source_system="Kpler",
        source_reference="kpler:export",
        updated_at_utc=now,
    )
    session.add(real)
    session.flush()
    removed = seed.retire_simulated_series(session)
    assert removed["vessels"] == 5
    assert session.query(LngCargoRecord).filter_by(source_system="Kpler_Sim").count() == 0


def test_reseeding_keeps_one_copy_of_the_simulated_history(session):
    from eurogas_nexus.db.models import FlowObservationRecord

    seed = _load()
    now = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, now)
    session.commit()
    first = session.query(FlowObservationRecord).count()
    seed.seed(session, now)
    session.commit()
    assert session.query(FlowObservationRecord).count() == first


# --- roll-forward after a paused server ----------------------------------------------


def _snapshot(session):
    """Every stored demo row's key and value, to prove earlier rows are never rewritten."""

    from eurogas_nexus.db.models import FlowObservationRecord, PowerObservationRecord
    from eurogas_nexus.db.models.observation import LngObservationRecord, StorageObservationRecord

    rows = {}
    for model, value in (
        (FlowObservationRecord, "original_value"),
        (StorageObservationRecord, "inventory_twh"),
        (LngObservationRecord, "send_out_twh_d"),
        (PowerObservationRecord, "value"),
        (MarketObservationRecord, "price"),
    ):
        for row in session.query(model):
            rows[(model.__name__, row.observation_id)] = getattr(row, value)
    return rows


def test_roll_forward_after_a_30_day_pause_ends_at_today_and_keeps_every_stored_row(session):
    from sqlalchemy import func

    from eurogas_nexus.db.models import (
        ContractDeliveryRecord,
        FlowObservationRecord,
        PowerObservationRecord,
    )

    seed = _load()
    seeded_at = datetime(2026, 10, 8, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=40)
    session.commit()
    # A tester's own edit to a demo row and a tester's own contract must survive.
    line = session.get(CreditLineRecord, "RHM")
    line.limit_amount = 5_000_000
    session.add(
        UpstreamResourceContractRecord(
            contract_id="tester-own-1", contract_name="Tester contract",
            resource_type="PIPELINE_IMPORT", delivery_point_name="TTF", gas_year="2026/27",
            delivery_quantity_mwh_per_day=1000.0, contract_price_gbp_mwh=30.0,
            settlement_frequency="monthly", upstream_payment_lag_days=20,
            screen_sale_cash_lag_days=1, delivery_tolerance_pct=5.0,
            nomination_tolerance_pct=2.0, annual_financing_rate_pct=5.0,
            allowed_exit_points=["TTF"], eligible_sale_modes=["LOCAL_MARKET_SALE"],
            created_at_utc=seeded_at, updated_at_utc=seeded_at,
        )
    )
    session.commit()
    before = _snapshot(session)

    later = datetime(2026, 11, 7, 9, tzinfo=UTC)  # the server was paused for 30 days
    counts = seed.roll_forward(session, later)
    session.commit()

    after = _snapshot(session)
    assert all(after[key] == value for key, value in before.items())  # nothing rewritten
    assert counts["physical_rows"] > 0
    # Oct 8 to Nov 6, every hub of the demo market.
    assert counts["month_ahead_rows"] == len(seed.DEMO_PRICE_HUBS) * 30
    newest_flow = session.query(func.max(FlowObservationRecord.period_start_utc)).scalar()
    assert seed._gas_day_of(newest_flow) == seed._closed_gas_days(later, 1)[0][0]
    newest_power = session.query(func.max(PowerObservationRecord.period_start_utc)).scalar()
    assert newest_power.date() == datetime(2026, 11, 6).date()
    curve = (
        session.query(MarketObservationRecord)
        .filter(MarketObservationRecord.source_reference == "demo:curve")
        .order_by(MarketObservationRecord.observed_at_utc.desc())
        .first()
    )
    assert curve.observed_at_utc.date() == later.date()
    assert all(
        (row.metadata_json or {}).get("simulated") is True
        for row in session.query(MarketObservationRecord)
    )
    # Every gas day of the pause is filled up to yesterday; today holds the nomination the
    # demo gas day records (``seed_demo_gas_day``), its allocation still pending.
    days = {day for (day,) in session.query(ContractDeliveryRecord.gas_day).filter(
        ContractDeliveryRecord.contract_id == "demo-haldor-24")}
    assert max(days) == datetime(2026, 11, 7).date()
    assert datetime(2026, 11, 6).date() in days and datetime(2026, 10, 20).date() in days
    assert session.get(ContractDeliveryRecord, ("demo-haldor-24", max(days))).allocated_mwh is None
    assert counts["outage_rows"] == 2  # the demo outages had ended during the pause
    assert session.get(CreditLineRecord, "RHM").limit_amount == 5_000_000
    assert session.get(UpstreamResourceContractRecord, "tester-own-1") is not None

    # Idempotent: a second start the same day adds nothing.
    total = len(after)
    again = seed.roll_forward(session, later)
    session.commit()
    assert again.get("physical_rows", 0) == 0
    assert again["curve_rows"] == again["month_ahead_rows"] == again["delivery_rows"] == 0
    assert again["outage_rows"] == 0
    assert len(_snapshot(session)) == total


def test_roll_forward_leaves_an_unseeded_store_alone(session):
    seed = _load()
    assert seed.roll_forward(session, datetime(2026, 11, 7, 9, tzinfo=UTC)) == {"seeded": 0}


def test_real_public_data_replaces_the_simulated_series_it_covers(session):
    """Once a real provider stored a series, the simulated one of the same scope goes: no
    reader mixes the two in one series or sums both. Only demo rows are removed, and a
    later roll-forward does not bring them back; the demo book and its prices stay."""

    from sqlalchemy import func

    from eurogas_nexus.db.models import FlowObservationRecord, FxObservationRecord
    from eurogas_nexus.db.models.observation import StorageObservationRecord

    seed = _load()
    seeded_at = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=20)
    session.commit()
    day = datetime(2026, 11, 5, 5, tzinfo=UTC)
    session.add_all([
        StorageObservationRecord(
            observation_id="gie-agsi-de", source_dataset="AGSI", facility_id="DE",
            facility_name="Germany", country="DE", inventory_twh=200.0,
            working_capacity_twh=250.0, fill_pct=80.0, period_start_utc=day,
            period_end_utc=day.replace(day=6), observed_at_utc=seeded_at, source_system="GIE",
            source_reference="gie", freshness="daily", research_only=True,
        ),
        StorageObservationRecord(
            observation_id="gie-agsi-eu", source_dataset="AGSI", facility_id="eu",
            facility_name="EU", country="eu", inventory_twh=900.0,
            working_capacity_twh=1100.0, fill_pct=81.0, period_start_utc=day,
            period_end_utc=day.replace(day=6), observed_at_utc=seeded_at, source_system="GIE",
            source_reference="gie", freshness="daily", research_only=True,
        ),
        FxObservationRecord(
            observation_id="ecb-gbp", pair="EURGBP", base_currency="EUR", quote_currency="GBP",
            rate=0.84, rate_type="reference", value_date="2026-11-06", observed_at_utc=seeded_at,
            source_system="ECB", source_reference="ecb", freshness="live", research_only=True,
        ),
    ])
    session.commit()
    sim_flows = session.query(FlowObservationRecord).count()
    # The demo holds a daily EUR/GBP history (for conversions at each day's rate): the days the
    # real ECB row covers go, the older simulated days stay so older prices still convert.
    sim_gbp = (
        session.query(FxObservationRecord)
        .filter_by(pair="EURGBP", source_system=seed.SOURCE)
        .filter(FxObservationRecord.value_date >= "2026-11-06")
        .count()
    )
    sim_gbp_older = (
        session.query(FxObservationRecord)
        .filter_by(pair="EURGBP", source_system=seed.SOURCE)
        .filter(FxObservationRecord.value_date < "2026-11-06")
        .count()
    )

    removed = seed.retire_simulated_series(session)
    session.commit()

    def storage(country):
        return {
            source for (source,) in session.query(StorageObservationRecord.source_system)
            .filter(func.upper(StorageObservationRecord.country) == country).distinct()
        }

    assert storage("DE") == {"GIE"} and storage("EU") == {"GIE"}  # "eu" covers "EU"
    assert storage("FR") == {seed.SOURCE}  # not covered: stays simulated, labelled so
    gbp = session.query(FxObservationRecord).filter_by(pair="EURGBP").all()
    assert all(row.source_system == "ECB" for row in gbp if row.value_date >= "2026-11-06")
    assert sum(row.source_system == seed.SOURCE for row in gbp) == sim_gbp_older > 1
    assert session.query(FxObservationRecord).filter_by(
        pair="EURUSD", source_system=seed.SOURCE
    ).count() > 0
    assert removed["storage"] == 40 and removed["fx"] == sim_gbp >= 1
    assert "flows" not in removed and session.query(FlowObservationRecord).count() == sim_flows
    assert session.query(MarketObservationRecord).count() > 0  # demo prices stay

    # Real flows arrive: the simulated network flows go; a roll-forward keeps them gone and
    # still rolls the demo book forward.
    session.add(seed._flow_row("entsog-x", "Real point", "OP", "entry", 10.0, day.date(), day,
                               day.replace(day=6), seeded_at))
    session.query(FlowObservationRecord).filter(
        FlowObservationRecord.observation_id.like("demo-%"),
        FlowObservationRecord.point_id == "entsog-x",
    ).update({"source_system": "ENTSOG", "observation_id": "entsog-real-x"},
             synchronize_session=False)
    session.commit()
    assert seed.retire_simulated_series(session)["flows"] == sim_flows
    session.commit()
    counts = seed.roll_forward(session, datetime(2026, 11, 12, 9, tzinfo=UTC))
    session.commit()
    assert counts["month_ahead_rows"] > 0
    assert {
        source for (source,) in session.query(FlowObservationRecord.source_system).distinct()
    } == {"ENTSOG"}
    assert storage("DE") == {"GIE"}


def test_demo_rates_convert_forward_and_give_way_to_real_fixings(session):
    """The demo holds daily simulated EUR reference rates and SONIA/€STR/SOFR fixings, so a
    demo price converts at its own day's rates (and a forward month at the derived forward,
    marked simulated). A real fixing of the same benchmark and day replaces the demo one
    instead of failing the one-fixing-per-day constraint."""

    from datetime import date

    from eurogas_nexus.application.market_normalisation import normalise_value
    from eurogas_nexus.db.models import FxObservationRecord, InterestRateObservationRecord
    from eurogas_nexus.domain.market.fx_forward import Delivery, FxHoldings
    from eurogas_nexus.domain.market.interest_rates import RateFixing

    seed = _load()
    seed.seed(session, datetime(2026, 11, 7, 9, tzinfo=UTC), history_days=20)
    session.commit()
    fixings = session.query(InterestRateObservationRecord).all()
    assert {row.benchmark_id for row in fixings} == {"SONIA", "ESTR", "SOFR"}
    assert all(row.source_system == seed.SOURCE for row in fixings)
    holdings = FxHoldings.from_rows(
        [
            {"pair": r.pair, "rate": r.rate, "rate_type": r.rate_type, "value_date": r.value_date,
             "source_system": r.source_system}
            for r in session.query(FxObservationRecord).all()
        ],
        [
            {"benchmark_id": r.benchmark_id, "value_date": r.value_date, "rate_pct": r.rate_pct,
             "source_system": r.source_system}
            for r in fixings
        ],
    )
    converted = normalise_value(
        78.0, "p/th", "EUR/MWh", holdings=holdings, as_of=date(2026, 11, 6),
        delivery=Delivery(date(2027, 1, 1), date(2027, 1, 31), "month", "Jan-27"),
    )
    assert converted["simulated"] is True
    assert converted["normalisation"]["fx"]["method"] == "derived: covered interest parity"
    # Twelve days earlier the demo still holds that day's rates.
    assert normalise_value(
        78.0, "p/th", "EUR/MWh", holdings=holdings, as_of=date(2026, 10, 26)
    )["simulated"] is True

    spec = importlib.util.spec_from_file_location(
        "ingest_interest_rates", SCRIPT.parent.parent / "ops" / "ingest_interest_rates.py"
    )
    ingest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ingest)
    real = RateFixing("SONIA", date(2026, 11, 6), 3.7271, "BOE", "boe-iadb:IUDSOIA")
    assert ingest.upsert(session, [real], now=datetime(2026, 11, 7, 10, tzinfo=UTC)) == (1, 0)
    session.commit()
    on_day = session.query(InterestRateObservationRecord).filter_by(
        benchmark_id="SONIA", value_date=date(2026, 11, 6)
    ).all()
    assert [(row.source_system, row.rate_pct) for row in on_day] == [("BOE", 3.7271)]
def test_the_running_unplanned_demo_outage_is_revised_so_it_stays_news(session):
    """The strip shows an outage for six hours after it is published: the demo revises its
    unplanned outage after five, so a demo opened at any hour has one live urgent item."""

    from eurogas_nexus.db.models import RemitUmmRecord

    seed = _load()
    seeded_at = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=10)
    session.commit()
    # Within five hours of the last publication: nothing new.
    assert seed._roll_outages(session, seeded_at + timedelta(hours=1)) == 0
    later = seeded_at + timedelta(hours=6)
    assert seed._roll_outages(session, later) == 1
    session.commit()
    revised = (
        session.query(RemitUmmRecord)
        .filter(RemitUmmRecord.message_id == "demo-umm-1")
        .order_by(RemitUmmRecord.version.desc())
        .first()
    )
    assert revised.version == 2 and revised.source_system == "DEMO"
    assert revised.published_at_utc.replace(tzinfo=UTC) == later
    assert revised.source_reference == "demo:umm"  # still marked as demo data
    assert revised.unavailable_capacity != 52.0  # a revision changes the size a little
    assert seed._roll_outages(session, later + timedelta(minutes=30)) == 0  # idempotent
    # The planned one is a schedule and is left as it is.
    planned = session.query(RemitUmmRecord).filter(RemitUmmRecord.message_id == "demo-umm-2")
    assert planned.count() == 1


def test_every_board_hub_has_a_simulated_market_that_a_real_one_replaces(session):
    """The owner asked for a complete demo market: every hub on the board has a simulated
    curve and month-ahead history, marked simulated, and a hub a provider prices gets no
    simulated series beside the real one."""

    from eurogas_nexus.domain.ontology.markets import european_gas_hubs

    seed = _load()
    seeded_at = datetime(2026, 10, 8, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=20)
    session.commit()
    hubs = {
        (row.metadata_json or {}).get("hub")
        for row in session.query(MarketObservationRecord)
        if (row.metadata_json or {}).get("tenor") == "month-ahead"
    }
    assert hubs == set(european_gas_hubs())
    assert all(
        (row.metadata_json or {}).get("simulated") is True and row.source_system.endswith("_Sim")
        for row in session.query(MarketObservationRecord)
    )
    # Plausible spreads: every continental hub within a few EUR of TTF on the same month.
    curve = {
        (row.metadata_json or {})["hub"]: row.price
        for row in session.query(MarketObservationRecord).filter_by(source_reference="demo:curve")
        if row.period_start_utc.month == 1
    }
    assert all(abs(curve[hub] - curve["TTF"]) < 4 for hub in curve if hub != "NBP")

    # A provider states THE's month-ahead of one day: THE keeps its simulated series, minus
    # that one product and day (a real row is never repeated as a simulated one).
    real_day = datetime(2026, 10, 19, 17, tzinfo=UTC)
    session.add(MarketObservationRecord(
        observation_id="eex-the-ma", market_venue="EEX", product="THE month-ahead", price=41.0,
        unit="EUR/MWh", currency="EUR", period_start_utc=datetime(2026, 11, 1, tzinfo=UTC),
        period_end_utc=datetime(2026, 12, 1, tzinfo=UTC), observed_at_utc=real_day,
        source_system="EEX", source_reference="eex:settlement", freshness="end_of_day",
        quality_score=1.0, research_only=True, metadata_json={"hub": "THE", "tenor": "month-ahead"},
    ))
    session.commit()
    later = datetime(2026, 10, 20, 9, tzinfo=UTC)
    seed.roll_forward(session, later)
    session.commit()
    rolled = [
        row for row in session.query(MarketObservationRecord)
        .filter(MarketObservationRecord.source_system == seed.SOURCE)
        .filter(MarketObservationRecord.observed_at_utc > seeded_at)
    ]
    assert {(row.metadata_json or {}).get("hub") for row in rolled} >= {"THE", "TTF"}
    assert all(row.metadata_json.get("simulated") is True for row in rolled)
    the_ma_days = {
        row.observed_at_utc.date() for row in rolled
        if row.metadata_json.get("hub") == "THE" and row.source_reference == "demo:history"
    }
    assert real_day.date() not in the_ma_days


def test_one_case_awaits_review_and_reseeding_keeps_one_copy(session):
    from eurogas_nexus.db.models.decision import DecisionCaseRecord

    seed = _load()
    seed.seed(session, datetime(2026, 11, 7, 9, tzinfo=UTC))
    session.commit()
    seed.seed(session, datetime(2026, 11, 8, 9, tzinfo=UTC))
    session.commit()

    cases = session.query(DecisionCaseRecord).all()
    assert [case.case_id for case in cases] == [seed.DEMO_REVIEW_CASE_ID]
    case = cases[0]
    assert case.status == "UNDER_REVIEW"
    assert case.created_by == "demo.trader"  # never a reviewer's own case
    assert case.gas_day == "2026-11-08"
    assert any("simulated" in warning.lower() for warning in case.warnings_json)


def test_a_real_fixing_for_the_same_day_is_not_written_again_as_demo(session):
    """interest_rate_observations is unique on (benchmark, day) across sources."""

    from eurogas_nexus.db.models import InterestRateObservationRecord

    seed = _load()
    now = datetime(2026, 11, 18, 9, tzinfo=UTC)
    session.add(
        InterestRateObservationRecord(
            observation_id="boe-sonia-2026-11-17", benchmark_id="SONIA", currency="GBP",
            value_date=datetime(2026, 11, 17).date(), rate_pct=3.97, day_count="ACT/365F",
            source_system="BOE", source_reference="boe:iadb", ingested_at_utc=now,
        )
    )
    session.flush()
    rows = seed._new_rows_only(session, seed._demo_rate_rows(now, 3))
    pairs = {
        (row.benchmark_id, row.value_date)
        for row in rows if isinstance(row, InterestRateObservationRecord)
    }
    assert ("SONIA", datetime(2026, 11, 17).date()) not in pairs
    assert ("ESTR", datetime(2026, 11, 17).date()) in pairs


def test_the_real_price_hub_read_runs_on_postgresql() -> None:
    """The read of the real price rows states hub and tenor as text (``->>``): PostgreSQL has no
    equality operator for a `json` column, so a comparison on the document itself stopped the
    demo's start there (SQLite, which these tests use, accepts it)."""

    from sqlalchemy.dialects import postgresql

    seed = _load()

    class _Recorder:
        def __init__(self) -> None:
            self.query = None

        def __call__(self, *columns):
            self.query = Session().query(*columns)
            return self

        def filter(self, *criteria):
            self.query = self.query.filter(*criteria)
            return self

        def distinct(self):
            self.query = self.query.distinct()
            return self

        def __iter__(self):
            return iter([])

    recorder = _Recorder()
    session = type("S", (), {"query": recorder})()
    assert seed._real_price_rows(session) == []
    sql = str(recorder.query.statement.compile(dialect=postgresql.dialect()))
    assert "metadata_json ->> " in sql
    assert "DISTINCT market_observations.metadata_json AS" not in sql


def test_an_older_volume_gets_the_newer_fixtures_and_keeps_tester_changes(session):
    from eurogas_nexus.db.models import TsoTariffRecord
    from eurogas_nexus.db.models.decision import DecisionCaseRecord

    seed = _load()
    seeded_at = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=5)
    session.commit()
    session.query(TsoTariffRecord).delete()
    session.query(DecisionCaseRecord).delete()
    # A volume seeded before contract kinds holds none of the typed demo contracts.
    from eurogas_nexus.db.models import UpstreamResourceContractRecord as Contract

    session.query(Contract).filter(Contract.master_contract_id.isnot(None)).delete()
    session.query(Contract).filter(Contract.contract_id.in_(seed.TYPED_DEMO_CONTRACTS)).delete()
    session.get(CreditLineRecord, "RHM").limit_amount = 5_000_000
    session.get(Contract, "demo-haldor-24").notes = "Demo contract (fictional)."
    session.commit()

    counts = seed.ensure_demo_fixtures(session, seeded_at)
    session.commit()
    from eurogas_nexus.application.simulated_tariffs import SIMULATED_PRODUCT_MULTIPLIERS

    assert counts == {
        # One row per leg and capacity product (yearly, monthly, daily; quant review
        # 2026-11-26). This expectation predated the short-term rows and missed the merge.
        "fixture_tariffs": len(seed.SIMULATED_TARIFFS) * len(SIMULATED_PRODUCT_MULTIPLIERS),
        "fixture_review_case": 1,
        # The LNG master, its cargo, the tender and the beach contract.
        "fixture_typed_contracts": 4,
        "contract_counterparties": 1,
    }
    # A demo contract still holding the seed's plain notes gets its counterparty named once.
    haldor = session.get(Contract, "demo-haldor-24")
    assert json.loads(haldor.notes)["counterparty"] == "Nordvik Petroleum ASA"
    kinds = {row.contract_id: row.contract_kind for row in session.query(Contract).all()}
    assert kinds["demo-mspa-atlantic-cn07"] == "LNG_CARGO"
    assert session.get(Contract, "demo-tender-skarv").kind_terms["schema"] == "upstream-tender/v2"
    assert kinds[seed.DEMO_BEACH_CONTRACT] == "BEACH_SUPPLY"
    assert session.get(CreditLineRecord, "RHM").limit_amount == 5_000_000
    assert seed.ensure_demo_fixtures(session, seeded_at) == {}


def test_a_simulated_henry_hub_series_rolls_forward_and_gives_way_to_eia(session):
    """CP-18: the demo market's own Henry Hub stream (labelled simulated), 400 days to
    yesterday; a paused server appends only the missing days; EIA rows retire it."""

    seed = _load()
    start = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, start)
    session.commit()
    rows = (
        session.query(MarketObservationRecord)
        .filter(MarketObservationRecord.product == "HH spot")
        .order_by(MarketObservationRecord.period_start_utc)
        .all()
    )
    assert len(rows) == seed.HISTORY_DAYS
    assert {row.source_system for row in rows} == {"DEMO_Sim"}
    assert all(row.metadata_json["simulated"] is True for row in rows)
    assert rows[-1].period_start_utc.date() == start.date() - timedelta(days=1)
    assert all(1.0 <= row.price <= 6.0 and row.unit == "USD/MMBtu" for row in rows)

    later = start + timedelta(days=5)
    assert seed._roll_henry_hub(session, later) == 5
    assert seed._roll_henry_hub(session, later) == 0  # nothing twice
    session.add(
        MarketObservationRecord(
            observation_id="eia-rngwhhd-2026-11-10",
            market_venue="EIA",
            product="HH spot",
            price=3.1,
            unit="USD/MMBtu",
            currency="USD",
            period_start_utc=datetime(2026, 11, 10, tzinfo=UTC),
            period_end_utc=datetime(2026, 11, 11, tzinfo=UTC),
            observed_at_utc=datetime(2026, 11, 10, 18, tzinfo=UTC),
            source_system="EIA",
            source_reference="eia",
            freshness="end_of_day",
            quality_score=1.0,
            research_only=True,
            metadata_json={"hub": "HH", "tenor": "spot"},
        )
    )
    session.flush()
    assert seed._roll_henry_hub(session, later + timedelta(days=1)) == 0
    left = session.query(MarketObservationRecord).filter_by(product="HH spot").all()
    assert [row.source_system for row in left] == ["EIA"]


def test_an_older_volume_gets_bands_storage_and_assumptions_but_not_removed_contracts(session):
    """Live finding 2026-11-19: a volume seeded by an older build showed "approved hedge
    bands: 0" and listed no storage spread. The top-up adds the bands of the demo contracts
    that still exist, the firm storage at CEGH and the demo assumption set; a contract a
    tester removed is not re-added, nor is its band."""

    from eurogas_nexus.db.models import (
        AssumptionSetRecord,
        AssumptionSetVersionRecord,
        AssumptionValueRecord,
        HedgeApprovalRecord,
        StorageFacilityMasterRecord,
    )

    seed = _load()
    seeded_at = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=2)
    session.commit()
    # What an older build left behind: no bands, no storage, no assumption set.
    session.query(HedgeApprovalRecord).delete()
    session.query(AssumptionValueRecord).delete()
    session.query(AssumptionSetVersionRecord).delete()
    session.query(AssumptionSetRecord).delete()
    session.query(StorageFacilityMasterRecord).delete()
    session.commit()

    counts = seed.ensure_demo_fixtures(session, seeded_at)
    session.commit()
    # The demo gas day's cash-out sets (one per book) were removed with the other sets.
    assert counts == {"fixture_hedge_approvals": 1, "fixture_storage": 1,
                      "fixture_assumption_set": 1, "fixture_cash_out_sets": 2}
    assert session.get(HedgeApprovalRecord, "demo-haldor-24") is not None
    assert session.get(StorageFacilityMasterRecord, seed.DEMO_STORAGE_ID).market_hub == "CEGH"
    version = session.get(AssumptionSetVersionRecord, seed.DEMO_ASSUMPTION_VERSION_ID)
    assert version.review_state == "approved"
    fees = {
        row.key: float(row.value)
        for row in session.query(AssumptionValueRecord).filter(
            AssumptionValueRecord.version_id == version.version_id)
    }
    assert set(fees) == {"storage.capacity_fee", "storage.injection_fee",
                         "storage.withdrawal_fee"}
    assert sum(fees.values()) == pytest.approx(3.8)
    assert seed.ensure_demo_fixtures(session, seeded_at) == {}

    # A tester removed the Haldor contract: its band does not come back.
    session.query(HedgeApprovalRecord).delete()
    session.query(UpstreamResourceContractRecord).filter(
        UpstreamResourceContractRecord.contract_id == "demo-haldor-24").delete()
    session.commit()
    assert "fixture_hedge_approvals" not in seed.ensure_demo_fixtures(session, seeded_at)
    assert session.get(UpstreamResourceContractRecord, "demo-haldor-24") is None


def test_the_board_quotes_the_gas_day_the_desk_trades_on(session, monkeypatch):
    """On gas day D the desk reads D's prompt: WD is gas day D, DA the next quoted day; WD and
    DA are a running snapshot per roll-forward, with a size and a last inside bid and offer.
    While the demo exchange feed quotes a hub, the roll-forward writes no WD or DA for it; with
    the feed on but quiet (outside its hours) or off, it writes them all."""

    from eurogas_nexus.db.models import MarketQuoteRecord

    seed = _load()
    monkeypatch.delenv(seed.EXCHANGE_FEED_SETTING, raising=False)
    thursday = datetime(2026, 12, 3, 9, tzinfo=UTC)
    seed.seed(session, thursday, history_days=3)
    session.commit()
    quotes = session.query(MarketQuoteRecord).filter(MarketQuoteRecord.hub == "TTF").all()
    by_code = {q.metadata_json["rolling_code"]: q for q in quotes}
    wd, da = by_code["WD"], by_code["DA"]
    assert wd.delivery_start_utc.date().isoformat() == "2026-12-03"
    assert da.delivery_start_utc.date().isoformat() == "2026-12-04"
    for quote in (wd, da):
        assert quote.simulated and quote.bid_price < quote.ask_price
        assert quote.bid_price <= quote.last_price <= quote.ask_price
        assert quote.bid_quantity_mwh and quote.ask_quantity_mwh
        assert quote.metadata_json["trading_day"] == "2026-12-03"
    # A later roll-forward the same day adds a new WD/DA snapshot, not a second curve.
    later = thursday + timedelta(hours=1)
    counts = seed.roll_forward(session, later)
    session.commit()
    hubs = {hub for hub, _currency in seed.DEMO_PRICE_HUBS}
    assert counts["market_quote_rows"] == 2 * len(hubs)
    # The default is on; a feed that has not ticked lately owns nothing.
    assert seed.demo_exchange_feed_running() is True
    assert seed.roll_forward(session, later + timedelta(minutes=30))["market_quote_rows"] == (
        2 * len(hubs)
    )
    feed_quote = MarketQuoteRecord(**{
        column.name: getattr(wd, column.name) for column in MarketQuoteRecord.__table__.columns
    })
    feed_quote.quote_id = "feed-ttf-wd"
    feed_quote.source_reference = seed.EXCHANGE_FEED_REFERENCE
    feed_quote.observed_at_utc = later + timedelta(minutes=58)
    session.add(feed_quote)
    session.commit()
    rolled = seed.roll_forward(session, later + timedelta(hours=1))
    assert rolled["market_quote_rows"] == 2 * (len(hubs) - 1)  # TTF is the feed's
    monkeypatch.setenv(seed.EXCHANGE_FEED_SETTING, "off")
    assert seed.demo_exchange_feed_running(session, later + timedelta(hours=1)) == set()


def test_a_friday_board_quotes_monday_as_day_ahead(session):
    from eurogas_nexus.db.models import MarketQuoteRecord

    seed = _load()
    friday = datetime(2026, 12, 4, 9, tzinfo=UTC)
    seed.seed(session, friday, history_days=2)
    session.commit()
    codes = {
        q.metadata_json["rolling_code"]: q.delivery_start_utc.date().isoformat()
        for q in session.query(MarketQuoteRecord).filter(MarketQuoteRecord.hub == "TTF")
    }
    assert codes["WD"] == "2026-12-04" and codes["DA"] == "2026-12-07"
    assert codes["WE"] == "2026-12-05"


def test_curve_months_a_year_apart_are_not_the_same_price(session):
    """QA-T-02 (seed part): the demo curve carries a small deterministic month-on-month drift,
    so the same calendar month a year further out is a different price, and the same day seeds
    the same curve."""

    seed = _load()
    seeded_at = datetime(2026, 11, 24, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=5)
    session.commit()
    curve = {
        (row.period_start_utc.year, row.period_start_utc.month): row.price
        for row in session.query(MarketObservationRecord).filter_by(source_reference="demo:curve")
        if (row.metadata_json or {}).get("hub") == "TTF"
    }
    assert curve[(2027, 12)] != curve[(2026, 12)]
    assert curve[(2027, 2)] != curve[(2026, 12)]  # same season, symmetric around January
    step = seed._CURVE_SHAPE["TTF"][0] * seed.CURVE_DRIFT_PER_MONTH
    assert curve[(2027, 12)] - curve[(2026, 12)] == pytest.approx(12 * step, abs=0.002)
    assert seed._forward_curve_price("TTF", seeded_at.date(), 3) == seed._forward_curve_price(
        "TTF", seeded_at.date(), 3
    )


def _newest_curve(session, hub):
    newest = (
        session.query(MarketObservationRecord.observed_at_utc)
        .filter_by(source_reference="demo:curve")
        .order_by(MarketObservationRecord.observed_at_utc.desc())
        .first()[0]
    )
    return {
        row.period_start_utc.date(): row.price
        for row in session.query(MarketObservationRecord).filter_by(
            source_reference="demo:curve", observed_at_utc=newest
        )
        if row.metadata_json["hub"] == hub
    }


def test_the_curve_is_anchored_to_the_newest_month_ahead_close(session):
    """Every hub's curve front month is its newest month-ahead close: on the seed, after a
    daily roll-forward and after one across a month turn."""

    seed = _load()
    seeded_at = datetime(2026, 11, 25, 9, tzinfo=UTC)
    seed.seed(session, seeded_at, history_days=20)
    session.commit()
    for now in (seeded_at, datetime(2026, 11, 26, 9, tzinfo=UTC),
                datetime(2026, 12, 3, 9, tzinfo=UTC)):
        if now != seeded_at:
            seed.roll_forward(session, now)
            session.commit()
        for hub, _currency in seed.DEMO_PRICE_HUBS:
            close = seed._last_history(session, hub)
            front = close.period_start_utc.date()
            assert front == seed._month_start(now.date(), 1)
            assert _newest_curve(session, hub)[front] == pytest.approx(close.price, abs=1e-6), (
                hub, now)
    rows = session.query(MarketObservationRecord).filter_by(source_reference="demo:curve").all()
    assert all(row.metadata_json["simulated"] is True and row.source_system.endswith("_Sim")
               for row in rows)


def test_the_feed_starts_the_front_month_from_the_stored_close(session):
    # Acceptance 2026-12-03, finding 2: NBP's stored settlement close for Jan-27 was 99.48
    # p/th while the board and the feed quoted it at 105.8, so "day change" read +6.36 p/th on
    # a quiet day. The stored close is now held in the same arbitrage band as the board, so the
    # board's month-ahead (M+1, the stored close carried to the board day) is that close.
    seed = _load()
    now = datetime(2026, 12, 3, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=40)
    session.commit()
    _closes, quotes = seed.demo_market_rows(session, now, 5)
    for hub in ("TTF", "NBP", "THE", "PEG"):
        close = (
            session.query(MarketObservationRecord)
            .filter(MarketObservationRecord.source_reference == "demo:history")
            .filter(MarketObservationRecord.product == f"{hub} month-ahead")
            .order_by(MarketObservationRecord.observed_at_utc.desc())
            .first()
        )
        months = [q for q in quotes if q["hub"] == hub
                  and q["delivery_start_utc"].month == close.period_start_utc.month
                  and q["delivery_end_utc"] - q["delivery_start_utc"] < timedelta(days=32)
                  and q["delivery_end_utc"] - q["delivery_start_utc"] > timedelta(days=27)]
        assert months, hub
        mid = (months[0]["bid_price"] + months[0]["ask_price"]) / 2
        assert mid == pytest.approx(close.price, abs=0.02), (hub, mid, close.price)


def test_the_eu_storage_total_is_the_sum_of_its_parts(session):
    # Acceptance 2026-12-03, finding 5c: the simulated EU total (82.3 %) sat above every
    # country listed (BE, DE, DK, FR, NL), which put the unlisted ones at about 95 %. The EU
    # total is now the listed countries' stock plus the rest of the EU a few points fuller.
    from eurogas_nexus.db.models import StorageObservationRecord

    seed = _load()
    seed.seed(session, datetime(2026, 12, 3, 9, tzinfo=UTC), history_days=40)
    session.commit()
    rows = session.query(StorageObservationRecord).filter(
        StorageObservationRecord.source_dataset == "AGSI").all()
    days: dict = {}
    for row in rows:
        days.setdefault(row.metadata_json["gasDayStart"], {})[row.country] = row
    newest = days[max(days)]
    eu = newest.pop("EU")
    stock = sum(row.inventory_twh for row in newest.values())
    capacity = sum(row.working_capacity_twh for row in newest.values())
    rest_fill = 100 * (eu.inventory_twh - stock) / (eu.working_capacity_twh - capacity)
    listed_fill = 100 * stock / capacity
    assert rest_fill == pytest.approx(listed_fill + seed.EU_REST_FILL_PREMIUM_PCT, abs=0.01)
    assert eu.fill_pct < max(row.fill_pct for row in newest.values()) + 10


def test_a_demo_outage_carries_one_exact_figure_in_the_unit_it_is_stated_in():
    # Acceptance 2026-12-03, finding 5d: the Haldor message read 552 GWh/d in the alert and
    # 51-52 mcm/d in the drawer: the seed stored mcm/d beside a GWh/d at its own calorific
    # value. The product converts no message across volume and energy
    # (``remit_umm.daily_figure``); the demo message is stated in GWh/d, the one figure.
    seed = _load()
    rows = seed._demo_outages(datetime(2026, 12, 3, 9, tzinfo=UTC))
    assert rows
    for row in rows:
        assert row.unit == "GWh/d"
        assert row.unavailable_gwh_d == row.unavailable_capacity
        assert row.unavailable_mcm_d is None
    haldor = next(row for row in rows if row.message_id == "demo-umm-1")
    assert haldor.unavailable_capacity / haldor.technical_capacity == pytest.approx(52 / 70)


def test_the_demo_regas_case_is_live_priced_and_marked_simulated(tmp_path, monkeypatch):
    # Acceptance 2026-12-03, finding 6: the demo had no auction case; the tester's cases were
    # priced by hand at 30.60 EUR/MWh. The demo now opens one case whose prices come from the
    # demo market (simulated: an illustration, not a bid level), none typed by hand.
    from eurogas_nexus.application.caller import firm_caller
    from eurogas_nexus.application.regas_auction import case_answer

    url = f"sqlite+pysqlite:///{tmp_path / 'desk.sqlite'}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    seed = _load()
    now = datetime.now(UTC)
    with Session(engine) as db:
        seed.seed(db, now, history_days=40)
        db.commit()
        data = case_answer(db, firm_caller(), seed.DEMO_REGAS_CASE_ID, now=now)
    answer = data["answer"]
    assert not any(name.startswith("price:") for name in answer["hand_entered"])
    assert answer["simulated"] is True and answer["state"] == "illustration"
    assert answer["hand_price_checks"] == []
    assert answer["days"] and all(day["class"] == "simulated" for day in answer["days"])
    # A slot weeks ahead has no gas-day price: each day reads its month's one price, said so.
    assert all("the month's price for gas day" in day["source"] for day in answer["days"])


_REAL_INDEX_HUBS = ("TTF", "NBP", "THE", "PVB")


def _real_daily_index(hub: str, day, price: float = 30.0, source: str = "EEX_PUBLIC"):
    """One published daily index row, as the public-price ingestion stores it."""

    return MarketObservationRecord(
        observation_id=f"pub-test-{hub}-{day:%Y%m%d}", market_venue="EEX",
        product=f"{hub} day-ahead", price=price, unit="EUR/MWh", currency="EUR",
        period_start_utc=datetime(day.year, day.month, day.day, tzinfo=UTC),
        period_end_utc=datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1),
        observed_at_utc=datetime(day.year, day.month, day.day, 17, tzinfo=UTC),
        source_system=source, source_reference="test:index", freshness="daily",
        quality_score=1.0, research_only=False,
        metadata_json={"hub": hub, "tenor": "day-ahead", "simulated": False,
                       "public_price": True},
    )


def _simulated_ladder(session, hub: str) -> set[str]:
    """The rolling product codes the demo board holds for ``hub`` (simulated quotes)."""

    from eurogas_nexus.db.models import MarketQuoteRecord

    return {
        (row.metadata_json or {}).get("rolling_code")
        for row in session.query(MarketQuoteRecord).filter(
            MarketQuoteRecord.source_system == "DEMO_Sim", MarketQuoteRecord.hub == hub,
            MarketQuoteRecord.source_reference == "demo:market")
    }


def test_a_real_daily_index_does_not_remove_a_hubs_simulated_ladder(session):
    """2026-12-13: one real index row each made TTF, NBP, THE and PVB lose the whole
    simulated ladder (no board quote, no feed anchor). A real row states one product and one
    day; everything else of the hub stays simulated and labelled so."""

    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    for hub in _REAL_INDEX_HUBS:
        session.add(_real_daily_index(hub, now.date()))
    session.commit()
    full = _simulated_ladder(session, "PEG")
    assert len(full) >= 20  # within-day to calendar years

    seed.roll_forward(session, now + timedelta(days=1))
    seed.retire_simulated_series(session)
    session.commit()

    for hub in _REAL_INDEX_HUBS:
        assert _simulated_ladder(session, hub) >= full, hub
    # The retirement removed no hub's series: only the product-and-day a real row states.
    held = {
        (row.metadata_json or {}).get("hub")
        for row in session.query(MarketObservationRecord)
        .filter(MarketObservationRecord.source_system == seed.SOURCE)
        .filter(MarketObservationRecord.source_reference == "demo:history")
    }
    assert set(_REAL_INDEX_HUBS) <= held
    # Every simulated row stays marked simulated; the real rows stay real.
    for row in session.query(MarketObservationRecord):
        if row.source_system == seed.SOURCE:
            assert row.metadata_json["simulated"] is True and row.research_only is True
        else:
            assert row.metadata_json["simulated"] is False
    from eurogas_nexus.db.models import MarketQuoteRecord

    quotes = session.query(MarketQuoteRecord).filter(MarketQuoteRecord.source_system == "DEMO_Sim")
    assert quotes.count() and all(
        quote.simulated is True and quote.freshness == "simulated" for quote in quotes
    )


def test_a_real_close_replaces_only_the_simulated_close_of_its_own_product_and_day(session):
    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    session.commit()
    real_day = (now - timedelta(days=3)).date()
    session.add(_real_daily_index("TTF", real_day))
    session.commit()

    def closes(tenor: str, day):
        return [
            row for row in session.query(MarketObservationRecord)
            .filter(MarketObservationRecord.source_system == seed.SOURCE)
            if (row.metadata_json or {}).get("hub") == "TTF"
            and (row.metadata_json or {}).get("tenor") == tenor
            and row.observed_at_utc.date() == day
        ]

    assert closes("day-ahead", real_day)  # simulated ones exist before
    day_before = real_day - timedelta(days=1)
    before_other = len(closes("within-day", real_day)) + len(closes("day-ahead", day_before))
    removed = seed.retire_simulated_series(session)
    assert removed.get("prices", 0) >= 1
    assert closes("day-ahead", real_day) == []
    after_other = len(closes("within-day", real_day)) + len(closes("day-ahead", day_before))
    assert after_other == before_other > 0
    assert seed.retire_simulated_series(session).get("prices", 0) == 0  # idempotent


def test_a_store_that_lost_those_ladders_recovers_on_the_next_roll_forward(session):
    """The live demo's state: the four hubs hold one real row and no simulated quotes."""

    from eurogas_nexus.db.models import MarketQuoteRecord

    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    for hub in _REAL_INDEX_HUBS:
        session.add(_real_daily_index(hub, now.date()))
    session.query(MarketQuoteRecord).filter(
        MarketQuoteRecord.hub.in_(_REAL_INDEX_HUBS), MarketQuoteRecord.source_system == "DEMO_Sim"
    ).delete(synchronize_session=False)
    session.query(MarketObservationRecord).filter(
        MarketObservationRecord.source_system == seed.SOURCE,
        MarketObservationRecord.source_reference == "demo:market",
        MarketObservationRecord.product.op("LIKE")("TTF %"),
    ).delete(synchronize_session=False)
    session.commit()
    assert _simulated_ladder(session, "TTF") == set()

    seed.roll_forward(session, now + timedelta(hours=2))
    session.commit()

    assert len(_simulated_ladder(session, "TTF")) >= 20
    assert any(
        row.observation_id.startswith("demo-mkt-TTF-")
        for row in session.query(MarketObservationRecord).filter(
            MarketObservationRecord.source_reference == "demo:market")
    )
    # The feed anchors every demo hub from the same board, the four real-index hubs included.
    feed_spec = importlib.util.spec_from_file_location(
        "exchange_feed_for_seed_test", SCRIPT.with_name("exchange_feed.py"))
    feed = importlib.util.module_from_spec(feed_spec)
    sys.modules["exchange_feed_for_seed_test"] = feed
    feed_spec.loader.exec_module(feed)
    anchored = {hub for hub, _code in feed.load_anchors(session, now + timedelta(hours=2))}
    assert anchored == {hub for hub, _currency in seed.DEMO_PRICE_HUBS}


def _board_mids(seed, session, now):
    return {(row["hub"], row["metadata_json"]["rolling_code"]): row["metadata_json"]["native_mid"]
            for row in seed.demo_board_now(session, now)}


def _real_row(hub, tenor, price, now, currency="EUR", unit="EUR/MWh", suffix=""):
    row = _real_daily_index(hub, now.date() - timedelta(days=1), price=price)
    row.observation_id = f"pub-lvl-{hub}-{tenor}{suffix}"
    row.product = f"{hub} {tenor}"
    row.currency, row.unit = currency, unit
    row.metadata_json = {**row.metadata_json, "tenor": tenor}
    return row


def test_one_factor_puts_the_whole_simulated_complex_at_the_real_level(session):
    """The real level is one scale factor (median over the hubs holding a real price) applied
    to every demo hub alike: simulated spreads keep their proportions, nothing becomes real,
    and an imbalance price or a garbage row is never read as a level."""

    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    session.commit()
    base = _board_mids(seed, session, now)
    ttf_ma = base[("TTF", "M+1")]
    assert seed._real_level_factor(session, now) == 1.0  # no real price: no factor

    history = {hub: seed._month_ahead_history(session, hub, now.date() - timedelta(days=10))
               for hub in ("TTF", "THE", "PVB", "NBP")}
    newest = {hub: rows[max(rows)][0] for hub, rows in history.items()}
    session.add_all([
        _real_row("TTF", "within-day", newest["TTF"] * 2.0, now),
        _real_row("THE", "within-day", newest["THE"] * 2.2, now),
        _real_row("PVB", "day-ahead", newest["PVB"] * 1.9, now),
        _real_row("NBP", "within-day", newest["NBP"] * 5.0, now, "GBP", "GBP/MWh"),  # > 4: out
        _real_row("PEG", "imbalance-long", 900.0, now),  # an imbalance price is no level
        _real_row("PSV", "day-ahead", -5.0, now),  # not a price
        _real_row("ZTP", "day-ahead", 1.0e6, now, unit="EUR/kWh"),  # not per MWh
    ])
    session.commit()
    factor = seed._real_level_factor(session, now)
    assert factor == pytest.approx(2.0, abs=0.02)  # median of 2.0, 2.2, 1.9 (NBP, PEG... out)
    # Read, the board does not jump (2026-12-14: the level is applied once, never per read);
    # the gap is folded into the daily closes over LEVEL_FOLD_DAYS gas days.
    assert _board_mids(seed, session, now) == base
    later = now
    for _day in range(seed.LEVEL_FOLD_DAYS + 1):
        later += timedelta(days=1)
        seed.roll_forward(session, later)
        session.commit()

    moved = _board_mids(seed, session, later)
    assert moved[("TTF", "M+1")] == pytest.approx(ttf_ma * factor, rel=0.1)
    # The designed spreads between simulated hubs are kept, in proportion, within rounding
    # and the demo market's own arbitrage band.
    for hub in ("PEG", "ZTP", "PSV", "CEGH"):
        assert moved[(hub, "M+1")] / moved[("TTF", "M+1")] == pytest.approx(
            base[(hub, "M+1")] / base[("TTF", "M+1")], rel=0.06), hub
    assert all(row["simulated"] is True and row["source_system"] == "DEMO_Sim"
               for row in seed.demo_board_now(session, later))


def test_the_level_shift_is_made_once_and_not_again_on_restart(session):
    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    ttf = seed._month_ahead_history(session, "TTF", now.date() - timedelta(days=10))
    real = max(ttf.values())[0] * 2.0
    session.add(_real_row("TTF", "within-day", real, now))
    session.commit()
    assert seed._real_level_factor(session, now) == pytest.approx(2.0, abs=0.02)
    first = _board_mids(seed, session, now)

    same = now + timedelta(hours=1)  # a restart on the same day: the same board, no 2nd shift
    seed.roll_forward(session, same)
    session.commit()
    assert _board_mids(seed, session, same)[("TTF", "M+1")] == first[("TTF", "M+1")]
    # The next day's close takes one fold step of the gap (LEVEL_FOLD_STEP), not the whole of
    # it; after LEVEL_FOLD_DAYS gas days the closes are at the real level and the factor is
    # about 1 again.
    later = now
    for day in range(1, seed.LEVEL_FOLD_DAYS + 2):
        later = now + timedelta(days=day, hours=1)
        session.add(_real_row("TTF", "within-day", real, later, suffix=f"-{day}"))
        session.commit()
        seed.roll_forward(session, later)
        session.commit()
        if day == 1:
            step = _board_mids(seed, session, later)[("TTF", "M+1")] / first[("TTF", "M+1")]
            assert 1.0 < step < (1 + seed.LEVEL_FOLD_STEP) * 1.05
    assert seed._real_level_factor(session, later) == pytest.approx(1.0, abs=0.15)
    again = seed.roll_forward(session, later)
    assert again["month_ahead_rows"] == 0
    assert _board_mids(seed, session, later)[("TTF", "M+1")] == pytest.approx(real, rel=0.1)


def test_a_fresh_seed_with_a_real_price_writes_history_curve_and_board_at_one_level(session):
    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    session.add(_real_row("TTF", "month-ahead", 74.0, now))
    session.commit()
    seed.seed(session, now, history_days=20)
    session.commit()

    history = seed._month_ahead_history(session, "TTF", now.date() - timedelta(days=30))
    assert history[max(history)][0] == pytest.approx(74.0, rel=0.12)
    front = [row.price for row in session.query(MarketObservationRecord).filter_by(
        source_reference="demo:curve", product=f"TTF {now:%b-%y}")]
    assert front and front[0] == pytest.approx(74.0, rel=0.15)
    assert seed._real_level_factor(session, now) == pytest.approx(1.0, abs=0.15)
    board = _board_mids(seed, session, now)
    assert board[("TTF", "M+1")] == pytest.approx(74.0, rel=0.15)
    # The complex moved together: every hub sits at the same new level, simulated.
    assert board[("PEG", "M+1")] > 60


def test_the_level_does_not_depend_on_the_order_real_rows_are_read_in(session):
    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    result = []
    for order in (("month-ahead", "day-ahead"), ("day-ahead", "month-ahead")):
        session.query(MarketObservationRecord).delete()
        for tenor in order:  # the same 17:00 stamp, different prices
            price = 40.0 if tenor == "month-ahead" else 44.0
            session.add(_real_row("PVB", tenor, price, now))
            session.flush()
        result.append(seed._real_level_factor(session, now, reference={"PVB": 20.0}))
    assert result == [2.0, 2.0]  # the front month, whichever was stored first


def test_retiring_covered_closes_reads_only_the_demo_window_and_batches(session):
    from sqlalchemy import event

    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    old = datetime(2016, 1, 1, tzinfo=UTC)
    for n in range(400):  # a public history far older than the demo's
        day = (old + timedelta(days=n)).date()
        session.add(_real_daily_index("TTF", day, source="MIBGAS"))
    for n in range(1, 6):
        session.add(_real_daily_index("PEG", (now - timedelta(days=n)).date()))
    session.commit()
    deletes = []
    event.listen(session.get_bind(), "before_cursor_execute",
                 lambda conn, cursor, statement, *rest: deletes.append(statement)
                 if statement.lstrip().upper().startswith("DELETE") else None)
    removed = seed.retire_simulated_series(session)
    assert removed["prices"] >= 5
    assert len(deletes) <= 5, len(deletes)


def test_a_paused_demo_catches_up_history_curve_and_board_at_the_real_level(session):
    """Offline for longer than the real-price lookback: the factor still reads the newest
    stored close, so the catch-up closes, the curve and the board sit at one level."""

    seed = _load()
    start = datetime(2026, 11, 20, 9, tzinfo=UTC)
    seed.seed(session, start, history_days=20)
    session.commit()
    stored = seed._last_history(session, "TTF")
    assert stored is not None
    now = start + timedelta(days=20)  # past BOARD_ANCHOR_LOOKBACK_DAYS
    real = float(stored.price) * 2.0
    session.add(_real_row("TTF", "within-day", real, now))
    session.commit()
    assert seed._real_level_factor(session, now) == pytest.approx(2.0, abs=0.05)

    seed.roll_forward(session, now)
    session.commit()

    history = seed._month_ahead_history(session, "TTF", now.date() - timedelta(days=19))
    caught_up = [price for day, (price, _at) in sorted(history.items())
                 if day > start.date()]
    # The gap is folded in over the first LEVEL_FOLD_DAYS caught-up gas days, then held.
    folded = caught_up[seed.LEVEL_FOLD_DAYS:]
    assert folded and all(price == pytest.approx(real, rel=0.2) for price in folded)
    step = 1 + seed.LEVEL_FOLD_STEP
    assert all(b / a < step * 1.1 for a, b in zip(caught_up, caught_up[1:], strict=False))
    closes = [row.price for row in session.query(MarketObservationRecord).filter(
        MarketObservationRecord.source_reference == "demo:market",
        MarketObservationRecord.observation_id.like("demo-mkt-TTF-day-ahead-%"),
        MarketObservationRecord.observed_at_utc > start + timedelta(days=seed.LEVEL_FOLD_DAYS))]
    assert closes and all(price == pytest.approx(real, rel=0.25) for price in closes)
    curve = [row.price for row in session.query(MarketObservationRecord).filter(
        MarketObservationRecord.source_reference == "demo:curve",
        MarketObservationRecord.product == f"TTF {now:%b-%y}",
        MarketObservationRecord.observed_at_utc > start)]
    assert curve and curve[-1] == pytest.approx(real, rel=0.2)
    assert _board_mids(seed, session, now)[("TTF", "M+1")] == pytest.approx(real, rel=0.2)


def test_recovered_closes_curve_and_board_agree_on_the_stored_level(session):
    """A store whose history is still at the invented level and whose close history is gone
    rebuilds closes at the level of the stored history, as the board reads it (2026-12-14:
    the level is the stored closes' own; a real price folds into new closes over days)."""

    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    stored = seed._last_history(session, "TTF")
    real = float(stored.price) * 2.0
    session.query(MarketObservationRecord).filter(
        MarketObservationRecord.source_reference == "demo:market").delete(
        synchronize_session=False)
    session.add(_real_row("TTF", "within-day", real, now))
    session.commit()

    seed.roll_forward(session, now + timedelta(hours=1))
    session.commit()
    closes = [row.price for row in session.query(MarketObservationRecord).filter(
        MarketObservationRecord.observation_id.like("demo-mkt-TTF-day-ahead-%"))]
    held = float(stored.price)
    assert closes and all(price == pytest.approx(held, rel=0.2) for price in closes)
    assert _board_mids(seed, session, now)[("TTF", "M+1")] == pytest.approx(held, rel=0.2)


def test_a_real_weekend_or_bom_close_replaces_the_simulated_one_of_that_day(session):
    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    day = (now - timedelta(days=3)).date()
    for label, key in (("we 12-13 Dec", "weekend"), ("bom Dec", "bom")):
        session.add(_real_row("TTF", label, 30.0, now, suffix=f"-{key}"))
        real = session.query(MarketObservationRecord).filter_by(
            observation_id=f"pub-lvl-TTF-{label}-{key}").one()
        real.observed_at_utc = datetime(day.year, day.month, day.day, 17, tzinfo=UTC)
    session.commit()

    def held(tenor):
        return [row for row in session.query(MarketObservationRecord).filter(
            MarketObservationRecord.source_system == seed.SOURCE)
            if (row.metadata_json or {}).get("hub") == "TTF"
            and (row.metadata_json or {}).get("tenor") == tenor
            and row.observed_at_utc.date() == day]

    before = len(held("weekend")) + len(held("bom"))
    seed.retire_simulated_series(session)
    assert len(held("weekend")) + len(held("bom")) < before
    # Neither enters the level: only like-for-like prompt and front-month prices do.
    assert seed._real_level_factor(session, now) == 1.0


def test_a_hub_with_stale_closes_is_backfilled_from_its_own_last_day(session):
    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=30)
    cutoff = now - timedelta(days=12)
    session.query(MarketObservationRecord).filter(
        MarketObservationRecord.source_reference == "demo:market",
        MarketObservationRecord.product.like("TTF %"),
        MarketObservationRecord.observed_at_utc > cutoff).delete(synchronize_session=False)
    session.commit()
    assert seed._demo_market_gap(session, now) >= 12

    seed.roll_forward(session, now + timedelta(hours=1))
    session.commit()
    newest = session.query(MarketObservationRecord.observed_at_utc).filter(
        MarketObservationRecord.source_reference == "demo:market",
        MarketObservationRecord.product.like("TTF %")).order_by(
        MarketObservationRecord.observed_at_utc.desc()).first()[0]
    assert newest.date() >= (now - timedelta(days=1)).date()


def test_a_real_price_observed_after_now_never_sets_the_level(session):
    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    later = _real_row("TTF", "within-day", 200.0, now + timedelta(days=3))
    later.observed_at_utc = now + timedelta(days=2)
    session.add(later)
    session.commit()
    assert seed._real_level_factor(session, now) == 1.0


# --- A re-seed replaces the demo desk: a tester's dependants go with the demo rows ---------


@pytest.fixture
def fk_session():
    """SQLite that enforces foreign keys, as PostgreSQL does (``ON DELETE RESTRICT``)."""

    from sqlalchemy import event

    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db


def _clone_contract(session, source_id, contract_id, **overrides):
    source = session.get(UpstreamResourceContractRecord, source_id)
    values = {
        column.name: getattr(source, column.name)
        for column in UpstreamResourceContractRecord.__table__.columns
    }
    values.update(contract_id=contract_id, contract_name=f"Tester {contract_id}",
                  book_id=None, **overrides)
    row = UpstreamResourceContractRecord(**values)
    session.add(row)
    session.flush()
    return row


def _revision(session, contract_id, number=1):
    from eurogas_nexus.db.models import UpstreamContractRevisionRecord

    session.add(UpstreamContractRevisionRecord(
        contract_revision_id=f"rev-{contract_id}-{number}", contract_id=contract_id,
        revision_number=number, schema_version="t", capture_origin="legacy_capture",
        snapshot_json="{}", display_metadata_json="{}", content_hash="h",
        recorded_at_utc=datetime(2026, 11, 7, tzinfo=UTC), recorded_by="tester",
    ))
    session.flush()


def test_the_database_enforces_the_contract_foreign_keys_here(fk_session):
    """Guards the fixture: without enforcement the tests below would prove nothing."""

    from sqlalchemy.exc import IntegrityError

    seed = _load()
    seed.seed(fk_session, datetime(2026, 11, 7, 9, tzinfo=UTC), history_days=3)
    fk_session.commit()
    _clone_contract(
        fk_session, "demo-haldor-24", "t-child", master_contract_id="demo-mspa-atlantic"
    )
    fk_session.commit()
    with pytest.raises(IntegrityError):
        fk_session.query(UpstreamResourceContractRecord).filter_by(
            contract_id="demo-mspa-atlantic").delete()
    fk_session.rollback()


def test_a_reseed_removes_a_testers_contract_under_a_demo_master_and_reports_it(fk_session):
    from eurogas_nexus.db.models import (
        ChangeRequestRecord,
        ContractDeliveryRecord,
        ContractTermRecord,
        HedgeApprovalRecord,
        UpstreamContractRevisionRecord,
    )

    seed = _load()
    now = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(fk_session, now, history_days=3)
    fk_session.commit()
    # The 2026-12-14 incident: an LNG cargo contract under the demo master, with revisions;
    # and a confirmation of that confirmation; and an independent tester contract.
    _clone_contract(fk_session, "demo-haldor-24", "test-late-ttf-cn",
                    master_contract_id="demo-mspa-atlantic", contract_kind="LNG_CARGO")
    _clone_contract(fk_session, "demo-haldor-24", "test-grandchild",
                    master_contract_id="test-late-ttf-cn")
    _clone_contract(fk_session, "demo-haldor-24", "test-independent")
    for cid in ("test-late-ttf-cn", "test-grandchild", "test-independent", "demo-haldor-24"):
        _revision(fk_session, cid)
    fk_session.add(ContractDeliveryRecord(
        contract_id="test-late-ttf-cn", gas_day=now.date(), nominated_mwh=1.0, allocated_mwh=1.0,
        source_system="t", source_reference="t", updated_at_utc=now,
    ))
    fk_session.add(ChangeRequestRecord(
        change_id="chg-1", action="risk.hedge_approval.update", kind="hedge_approval",
        resource="hedge_approval:test-late-ttf-cn", target_key="x", subject="x", payload={},
        after_json={}, state="pending", proposed_by="t", proposed_at_utc=now,
    ))
    fk_session.add(ContractTermRecord(
        term_row_id="term-1", contract_id="test-independent", term_key="k", term_type="k",
        revision=1, status="proposed", params_json={}, origin="hand", recorded_by="t",
        recorded_at_utc=now,
    ))
    fk_session.commit()

    seed.seed(fk_session, now, history_days=3)  # PostgreSQL's RESTRICT would have failed here
    fk_session.commit()

    ids = {row[0] for row in fk_session.query(UpstreamResourceContractRecord.contract_id)}
    assert "test-late-ttf-cn" not in ids and "test-grandchild" not in ids
    assert "test-independent" in ids  # depends on no demo row: untouched
    assert {r[0] for r in fk_session.query(UpstreamContractRevisionRecord.contract_id)} == {
        "test-independent"}
    assert fk_session.query(ContractDeliveryRecord).filter_by(
        contract_id="test-late-ttf-cn").count() == 0
    assert fk_session.query(ChangeRequestRecord).count() == 0
    assert fk_session.query(ContractTermRecord).count() == 1
    removed = fk_session.info["demo_reseed_removed"]
    assert sorted(removed["contracts"]) == ["test-grandchild", "test-late-ttf-cn"]
    assert sorted(removed["upstream_contract_revisions"]) == [
        "rev-demo-haldor-24-1", "rev-test-grandchild-1", "rev-test-late-ttf-cn-1"]
    assert removed["contract_daily_deliveries"] == ["test-late-ttf-cn"]
    text = seed.describe_reseed_removed(removed)
    assert "test-late-ttf-cn" in text and "contracts: 2" in text
    assert HedgeApprovalRecord is not None


def test_a_reseed_removes_a_testers_contract_naming_a_demo_cargo_and_hedges_on_it(fk_session):
    from eurogas_nexus.db.models import LngCargoHedgeRecord

    seed = _load()
    now = datetime(2026, 11, 7, 9, tzinfo=UTC)
    seed.seed(fk_session, now, history_days=3)
    seed.seed_lng_disruption_case(fk_session, now)  # the D1 cargoes (demo-lng-a ...)
    fk_session.commit()
    _clone_contract(fk_session, "demo-haldor-24", "test-names-cargo",
                    contract_kind="LNG_CARGO", kind_terms={"lng_cargo_id": "demo-lng-a"})
    _clone_contract(fk_session, "demo-haldor-24", "test-other-cargo",
                    contract_kind="LNG_CARGO", kind_terms={"lng_cargo_id": "tester-vessel"})
    fk_session.add(LngCargoHedgeRecord(
        link_id="hedge-1", cargo_id="demo-lng-a", hub="TTF", delivery_month="2026-12",
        mwh=-1000, created_at_utc=now, created_by="tester"))
    fk_session.commit()

    seed.seed(fk_session, now, history_days=3)
    fk_session.commit()

    ids = {row[0] for row in fk_session.query(UpstreamResourceContractRecord.contract_id)}
    assert "test-names-cargo" not in ids and "test-other-cargo" in ids
    assert fk_session.query(LngCargoHedgeRecord).count() == 0
    removed = fk_session.info["demo_reseed_removed"]
    assert removed["contracts"] == ["test-names-cargo"]
    assert removed["lng_cargo_hedges"] == ["hedge-1"]


def test_a_failed_seed_names_the_blocking_constraint_and_exits_nonzero(
    tmp_path, monkeypatch, capsys
):
    from eurogas_nexus.db.session import dispose_cached_engines

    seed = _load()
    url = f"sqlite+pysqlite:///{(tmp_path / 'demo.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    engine = create_engine(url)
    Base.metadata.create_all(engine)

    def boom(session, now, **kwargs):
        raise RuntimeError('violates foreign key constraint "fk_x" on table "t"')

    monkeypatch.setattr(seed, "seed", boom)
    try:
        assert seed.main(["--now", "2026-11-07T09:00:00+00:00"]) == 1
    finally:
        engine.dispose()
        dispose_cached_engines()
    err = capsys.readouterr().err
    assert "DEMO SEED FAILED" in err and 'constraint "fk_x" on table "t"' in err


def _anchors_and_closes(seed, session, now):
    """Every hub's board anchor and newest stored month-ahead close, to the cent."""

    since = now.date() - timedelta(days=seed.BOARD_ANCHOR_LOOKBACK_DAYS)
    out = {}
    for hub, _currency in seed.DEMO_PRICE_HUBS:
        history = seed._month_ahead_history(session, hub, since)
        newest = history[max(history)][0]
        anchor, _at = seed._board_anchor(history, 1.0)
        out[hub] = (round(anchor, 2), round(newest, 2))
    mids = {key: round(mid, 2) for key, mid in _board_mids(seed, session, now).items()
            if key[1] in ("M+1", "M+2", "Q+1")}
    return out, mids


def test_restarts_and_rolls_never_move_the_simulated_level(session):
    """Live demo, 2026-12-14: a redeploy moved TTF month-ahead 73.70 to 71.58 because every
    roll applied the real level again. With a real index slightly off the simulated close,
    rolls and restarts on one day leave every hub's board anchor, newest close and curve
    products unchanged to the cent; across days the closes move only by the daily model's own
    step: exactly as a store with no real index at all."""

    seed = _load()
    now = datetime(2026, 12, 13, 9, tzinfo=UTC)
    seed.seed(session, now, history_days=20)
    session.commit()
    # The same store with no real price at all: the daily model's own steps.
    plain_engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(plain_engine)
    plain = Session(plain_engine)
    seed.seed(plain, now, history_days=20)
    plain.commit()
    ttf = seed._last_history(session, "TTF")
    # Within the dead band: 2 % above the simulated close.
    session.add(_real_row("TTF", "within-day", float(ttf.price) * 1.02, now))
    session.commit()
    assert seed._real_level_factor(session, now) == pytest.approx(1.02, abs=1e-6)

    first = _anchors_and_closes(seed, session, now)
    for hours in (1, 2, 3, 3, 5):  # hourly rolls, and restarts (a roll at the same instant)
        same = now + timedelta(hours=hours)
        seed.roll_forward(session, same)
        session.commit()
        assert _anchors_and_closes(seed, session, same)[0] == first[0], hours
        assert _anchors_and_closes(seed, session, same)[1] == first[1], hours

    for day in (1, 2, 3):
        later = now + timedelta(days=day, hours=1)
        session.add(_real_row("TTF", "within-day", float(ttf.price) * 0.98, later,
                              suffix=f"-{day}"))
        session.commit()
        for store in (session, plain):
            seed.roll_forward(store, later)
            seed.roll_forward(store, later + timedelta(minutes=30))  # and a restart
            store.commit()
        # The real index changes nothing: the day's step is the model's own.
        assert (_anchors_and_closes(seed, session, later)[0]
                == _anchors_and_closes(seed, plain, later)[0]), day
    plain.close()
