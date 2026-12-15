"""The demo book rolls with the clock (owner, 2026-12-13).

"If I deploy the demo server 10 days from now, would it just generate a bunch of outdated
positions and contracts?" On any day the demo is seeded or rolled forward its LNG book holds
completed cargoes (delivered, with the history the point-in-time reads need), cargoes in
progress and upcoming ones to sell forward, and a second roll the same day changes nothing.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    LngCargoHedgeRecord,
    LngCargoRecord,
    MarketEventRecord,
    RegasSlotRecord,
    ScreenOrderObservationRecord,
    UpstreamResourceContractRecord,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "demo" / "seed_demo_desk.py"
SEEDED = datetime(2026, 11, 27, 9, tzinfo=UTC)


def _load():
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed_desk(seed, session, now, history_days):
    """What the demo start does on a first run: the desk, then its LNG book from that date."""

    seed.seed(session, now, history_days=history_days)
    session.flush()
    seed.roll_demo_book(session, now)


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db


def _aware(value):
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


def _open_legs(session, cargo_id):
    return session.query(LngCargoHedgeRecord).filter(
        LngCargoHedgeRecord.cargo_id == cargo_id,
        LngCargoHedgeRecord.retired_at_utc.is_(None)).all()


def _book_state(session) -> dict:
    """Every row the book writes, as stored, to prove a second roll rewrites nothing."""

    from eurogas_nexus.db.models.decision import DecisionCaseRecord

    state = {}
    for row in session.query(LngCargoRecord):
        state[("cargo", row.cargo_id)] = (row.status, _aware(row.updated_at_utc))
    for row in session.query(LngCargoHedgeRecord):
        state[("hedge", row.link_id)] = (row.retired_at_utc, row.mwh)
    for row in session.query(DecisionCaseRecord):
        state[("case", row.case_id)] = (row.status, row.snapshot_id)
    for row in session.query(UpstreamResourceContractRecord):
        state[("contract", row.contract_id)] = _aware(row.updated_at_utc)
    state["events"] = session.query(MarketEventRecord).count()
    return state


def _check_groups(seed, session, now: datetime) -> None:
    """Completed, in progress and upcoming, each populated, and nothing stale."""

    from eurogas_nexus.application.valuation_snapshot import replay_snapshot
    from eurogas_nexus.db.models import GasDayScheduleLineRecord, RegasAuctionCaseRecord
    from eurogas_nexus.db.models.decision import DecisionCaseRecord
    from eurogas_nexus.domain.lng.in_transit import last_trading_day
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    book = seed._load_demo_book()
    today = now.date()
    cargoes = (session.query(LngCargoRecord)
               .filter(LngCargoRecord.cargo_id.like("demo-bk-cargo-%"))
               .order_by(LngCargoRecord.eta_utc).all())
    slots = {row.cargo_id: row for row in session.query(RegasSlotRecord)}

    # Completed: delivered, every hedge settled, with the steps it went through as revisions
    # and the hedge decision decided on prices frozen at the decision.
    delivered = [row for row in cargoes if row.status == "delivered"]
    assert delivered, now
    for row in delivered:
        assert not _open_legs(session, row.cargo_id), row.cargo_id
        assert _aware(slots[row.cargo_id].window_end_utc) <= now
    revisions = session.query(MarketEventRecord).filter(
        MarketEventRecord.subject_key == f"cargo:{delivered[-1].cargo_id}").count()
    assert revisions >= 4  # known, laden, discharging, delivered (and the hedge changes)
    decided = [session.get(DecisionCaseRecord, f"case-demo-bk-{row.cargo_id[-8:]}")
               for row in delivered]
    decided = [case for case in decided if case is not None]
    assert decided and all(case.status == "DECIDED" for case in decided)
    assert all(replay_snapshot(session, case.snapshot_id) is not None for case in decided)

    # In progress: one sending out now, the next laden and due within the spacing, on its slot;
    # today's and tomorrow's gas day; an open regas auction still to close.
    discharging = [row for row in cargoes if row.status == "discharging"]
    assert discharging, now
    for row in discharging:
        slot = slots[row.cargo_id]
        assert _aware(slot.window_start_utc) <= now < _aware(slot.window_end_utc)
    laden = [row for row in cargoes if row.status == "laden"]
    assert any(now < _aware(row.eta_utc) <= now + timedelta(days=book.SPACING_DAYS + 1)
               and row.cargo_id in slots for row in laden), now
    gas_day = date.fromisoformat(gas_day_label(now))
    for day in (gas_day, gas_day + timedelta(days=1)):
        assert session.get(GasDayScheduleLineRecord, f"demo-gd-{day:%Y%m%d}-uk-offtake")
    case = session.get(RegasAuctionCaseRecord, seed.DEMO_REGAS_CASE_ID)
    assert case.state == "open" and _aware(case.auction_closes_at_utc) > now

    # Upcoming: weeks to three months ahead, hedged, part-hedged and open; one open cargo's
    # send-out in a month whose contract still trades; a hub-index cargo purchase ahead.
    ahead = [row for row in cargoes if _aware(row.eta_utc) > now + timedelta(days=14)]
    assert len(ahead) >= 5
    assert max(_aware(row.eta_utc) for row in ahead) >= now + timedelta(days=75)
    unhedged_trading = [
        row for row in ahead if not _open_legs(session, row.cargo_id)
        and today <= last_trading_day(f"{_aware(row.eta_utc):%Y-%m}")
    ]
    assert unhedged_trading, now
    hedged = [row for row in cargoes if row.status != "delivered" and _open_legs(session,
                                                                              row.cargo_id)]
    assert hedged, now
    index_contracts = [
        row for row in session.query(UpstreamResourceContractRecord)
        .filter(UpstreamResourceContractRecord.contract_id.like("demo-bk-cn-%"))
        if row.kind_terms["price_formula"] == "hub" and row.kind_terms["hub_index"] == "TTF"
        and row.kind_terms["constant"] == -0.1
    ]
    assert any(session.get(LngCargoRecord, row.kind_terms["lng_cargo_id"]).status != "delivered"
               for row in index_contracts)
    for row in index_contracts:
        arrives = date.fromisoformat(row.kind_terms["window_start"]) + timedelta(days=2)
        assert row.kind_terms["pricing_month"] > f"{arrives:%Y-%m}"  # the month after arrival

    # Nothing stale: no laden cargo whose ETA is more than a day gone (every demo cargo, the
    # D1 and Operations ones too), no futures leg open in a contract that stopped trading.
    for row in session.query(LngCargoRecord).filter(LngCargoRecord.book_id.isnot(None)):
        if row.status == "laden":
            assert _aware(row.eta_utc) >= now - timedelta(days=1), row.cargo_id
    for leg in session.query(LngCargoHedgeRecord).filter(
            LngCargoHedgeRecord.retired_at_utc.is_(None)):
        if leg.reference.endswith(":delivery"):
            # Expired futures delivering against a cargo still sending out that month.
            assert session.get(LngCargoRecord, leg.cargo_id).status != "delivered"
            continue
        assert today <= last_trading_day(leg.delivery_month), (leg.link_id, today)
        order = session.get(ScreenOrderObservationRecord, leg.reference)
        assert order is not None and order.side == "SELL" and order.book_id == "demo-lng-atlantic"


def test_the_book_holds_completed_in_progress_and_upcoming_on_any_day(session):
    seed = _load()
    _seed_desk(seed, session, SEEDED, 20)
    session.commit()
    _check_groups(seed, session, SEEDED)

    for days in (10, 40):
        now = SEEDED + timedelta(days=days)
        seed.roll_forward(session, now)
        session.commit()
        _check_groups(seed, session, now)
        # Idempotent: the same day again writes nothing and moves nothing.
        before = _book_state(session)
        again = seed.roll_demo_book(session, now)
        session.commit()
        assert not {key: value for key, value in again.items() if value}, again
        assert _book_state(session) == before

    # A cargo whose send-out ended more than KEEP_DAYS ago is gone with its rows.
    book = seed._load_demo_book()
    cutoff = SEEDED + timedelta(days=40) - timedelta(days=book.KEEP_DAYS)
    for slot in session.query(RegasSlotRecord).filter(RegasSlotRecord.slot_id.like("demo-bk-%")):
        assert _aware(slot.window_end_utc) >= cutoff


def test_a_fresh_seed_and_a_rolled_store_agree(session, monkeypatch):
    """Deterministic: seeding on day D+10 gives the same cargoes, statuses and hedges as a
    store seeded on D and rolled to D+10."""

    seed = _load()
    _seed_desk(seed, session, SEEDED, 5)
    session.commit()
    later = SEEDED + timedelta(days=10)
    seed.roll_forward(session, later)
    session.commit()

    def book(db):
        cargoes = {row.cargo_id: (row.status, _aware(row.eta_utc), row.energy_gwh)
                   for row in db.query(LngCargoRecord)
                   if row.cargo_id.startswith("demo-bk-")}
        legs = {(row.cargo_id, row.delivery_month, row.reference, float(row.mwh))
                for row in db.query(LngCargoHedgeRecord) if row.retired_at_utc is None}
        return cargoes, legs

    rolled = book(session)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as fresh:
        _seed_desk(seed, fresh, later, 5)
        fresh.commit()
        seeded = book(fresh)
    # The rolled store keeps the older completed cargoes a fresh seed no longer writes; on
    # every cargo both hold, they agree.
    common = set(rolled[0]) & set(seeded[0])
    assert len(common) >= 10
    assert {key: rolled[0][key] for key in common} == {key: seeded[0][key] for key in common}
    assert {leg for leg in rolled[1] if leg[0] in common} == {
        leg for leg in seeded[1] if leg[0] in common}


def test_a_testers_edit_of_a_demo_cargo_and_its_hedges_is_kept(session):
    from eurogas_nexus.application.lng_positions_import import store_lng_rows

    seed = _load()
    _seed_desk(seed, session, SEEDED, 5)
    session.commit()
    book = seed._load_demo_book()
    upcoming = [cargo for cargo in book.programme(SEEDED.date(), back_days=0, ahead_days=90)
                if cargo.eta > SEEDED + timedelta(days=30)]
    edited, hedged_by_tester = upcoming[0], upcoming[1]
    # A tester imports a positions file restating one cargo's ETA ...
    moved = edited.eta + timedelta(days=3)
    store_lng_rows(session, "cargo", [{"cargo_id": edited.cargo_id, "eta_utc": moved,
                                       "source_system": "TESTER_FILE",
                                       "source_reference": "tester.csv",
                                       "updated_at_utc": SEEDED}], now_utc=SEEDED)
    # ... and records their own hedge on another.
    session.add(LngCargoHedgeRecord(
        link_id="tester-leg", cargo_id=hedged_by_tester.cargo_id, hub="TTF",
        delivery_month=f"{hedged_by_tester.eta:%Y-%m}", mwh=-1_000, reference="my trade",
        created_at_utc=SEEDED, created_by="tester@example.test"))
    session.commit()

    later = SEEDED + timedelta(days=60)  # both cargoes have arrived and delivered since
    counts = seed.roll_demo_book(session, later)
    session.commit()
    assert counts.get("book_kept_edited", 0) >= 1
    row = session.get(LngCargoRecord, edited.cargo_id)
    assert row.status == "loading" and _aware(row.eta_utc) == moved
    assert row.source_system == "TESTER_FILE"
    # The tester's hedge stands alone: no programme hedge added, theirs not retired.
    legs = session.query(LngCargoHedgeRecord).filter(
        LngCargoHedgeRecord.cargo_id == hedged_by_tester.cargo_id).all()
    assert [(leg.link_id, leg.retired_at_utc) for leg in legs] == [("tester-leg", None)]
    # A second roll keeps both as they are.
    seed.roll_demo_book(session, later + timedelta(days=1))
    assert session.get(LngCargoRecord, edited.cargo_id).status == "loading"


def test_a_delivered_cargo_withdraws_its_open_alerts(session):
    """The live demo showed "Critical: Hedges no longer match Solace (demo-lng-c)" for a cargo
    that should have delivered: ageing it ends its open role alerts."""

    from eurogas_nexus.application.lng_cargo_alerts import fingerprint
    from eurogas_nexus.db.models import MonitoringAlertRecord

    seed = _load()
    _seed_desk(seed, session, SEEDED, 5)
    seed.seed_lng_disruption_case(session, SEEDED)
    session.commit()
    seed.roll_demo_book(session, SEEDED)  # publishes the D1 cargoes' first revisions
    session.add(MonitoringAlertRecord(
        alert_id="alert-solace", fingerprint=fingerprint("demo-lng-c", "trader"),
        category="lng_hedge", alert_type="cargo_hedge_proposal", severity="critical",
        status="open", title_en="Hedges no longer match Solace (demo-lng-c)",
        title_zh_cn="套保不匹配", message_en="sell at short notice", message_zh_cn="短期卖出",
        entity_type="cargo", entity_id="demo-lng-c", event_time_utc=SEEDED,
        detected_at_utc=SEEDED, updated_at_utc=SEEDED, occurrence_count=1,
        evidence_snapshot={}, source_refs=[], warnings=[], llm_provider_id="none",
        llm_status="skipped", simulated=True, human_review_required=True,
    ))
    session.commit()
    seed.roll_demo_book(session, SEEDED + timedelta(days=40))
    session.commit()
    assert session.get(LngCargoRecord, "demo-lng-c").status == "delivered"
    alert = session.get(MonitoringAlertRecord, "alert-solace")
    assert alert.status == "resolved" and alert.resolved_at_utc is not None


def test_point_in_time_reads_of_a_completed_cargo_return_what_was_known_then(session):
    """A decided hedge case keeps the prices it was decided on; reading the store as of the
    decision gives the same figure, and the cargo's revisions say what was known when."""

    from eurogas_nexus.application.as_of_reads import market_observations_as_of
    from eurogas_nexus.application.caller import firm_caller
    from eurogas_nexus.application.lng_in_transit import _previous_state, plan_of_state
    from eurogas_nexus.application.valuation_snapshot import (
        open_valuation_snapshot,
        replay_snapshot,
    )
    from eurogas_nexus.db.models.decision import DecisionCaseDecisionRecord, DecisionCaseRecord
    from eurogas_nexus.domain.valuation.periods import DeliveryPeriod

    seed = _load()
    _seed_desk(seed, session, SEEDED, 120)
    session.commit()
    book = seed._load_demo_book()
    completed = [cargo for cargo in book.programme(SEEDED.date(), back_days=40, ahead_days=0)
                 if cargo.share is not None and cargo.slot_end < SEEDED
                 and session.get(DecisionCaseRecord, cargo.case_id) is not None]
    cargo = completed[-1]
    case = session.get(DecisionCaseRecord, cargo.case_id)
    record = session.query(DecisionCaseDecisionRecord).filter_by(case_id=cargo.case_id).one()
    assert _aware(record.recorded_at_utc) == cargo.hedge_at == _aware(case.updated_at_utc)
    # The front month the desk was quoting at the decision (a month further out may have had
    # no price held then, and its snapshot says so).
    month = book._front_month(cargo.hedge_at)
    period = DeliveryPeriod.month(int(month[:4]), int(month[5:]))

    stored = replay_snapshot(session, case.snapshot_id).price(cargo.hub, period)
    assert stored.held
    again = open_valuation_snapshot(session, caller=firm_caller(session=session),
                                    as_of_utc=cargo.hedge_at, book_id=book.BOOK_ID,
                                    demo_desk=True).price(cargo.hub, period)
    assert again.value == stored.value
    # Nothing observed after the decision was known to it.
    for row in market_observations_as_of(session, cargo.hedge_at):
        assert row["known_from_utc"] is None or row["known_from_utc"] <= cargo.hedge_at.isoformat()

    # The cargo's own history: the revision before delivery was a discharging cargo, and the
    # plan rebuilt from it is the plan as it stood then.
    previous = _previous_state(session, cargo.cargo_id)
    assert previous is not None
    before, _meta = previous
    assert before["status"] == "discharging"
    rebuilt, _plan = plan_of_state(session, cargo.cargo_id, before, now=cargo.eta)
    assert rebuilt is not None


def test_the_regas_cases_open_over_the_api(tmp_path, monkeypatch):
    """A seeded agency case was a placeholder (``inputs={"demo": true}``) and answered 409
    "case_inputs_incomplete"; one an older build stored is given real inputs on the roll."""

    from fastapi.testclient import TestClient

    from eurogas_nexus.api.app import create_app
    from eurogas_nexus.db.models import RegasAuctionCaseRecord
    from eurogas_nexus.db.repositories.identity import (
        create_identity_api_key,
        create_identity_principal,
    )

    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    seed = _load()
    now = datetime.now(UTC)
    with Session(engine) as db:
        _seed_desk(seed, db, now, 10)
        agency = db.query(RegasAuctionCaseRecord).filter(
            RegasAuctionCaseRecord.case_id.like("demo-ops-agency-%")).first()
        agency.inputs = {"demo": True}  # as an older build stored it
        db.commit()
        assert seed.roll_demo_book(db, now)["regas_placeholders_fixed"] == 1
        owner = create_identity_principal(db, name="desk-trader", display_name="Trader",
                                          role="ANALYST", data_scopes=["*"])
        _, bearer = create_identity_api_key(db, owner.principal_id, display_name="desk",
                                            scopes=["*"])
        db.commit()
        ids = [row.case_id for row in db.query(RegasAuctionCaseRecord)]
    client = TestClient(create_app(), headers={"X-Eurogas-Identity": bearer,
                                               "X-Eurogas-Api-Key": "test-public-api-token"})
    assert seed.DEMO_REGAS_CASE_ID in ids and any(i.startswith("demo-ops-agency-") for i in ids)
    for case_id in ids:
        response = client.get(f"/api/desk/regas-auctions/{case_id}")
        assert response.status_code == 200, (case_id, response.text)


def test_cargoes_written_before_the_full_size_finish_at_their_size(session, monkeypatch):
    """Owner, 2026-12-14: the demo is scaled up to full-size cargoes. A demo already running
    holds cargoes written at the old size (60 to 70 GWh): rolled forward, they finish at that
    size with their slot and hedges, never half-migrated; every cargo written from then on is
    full size, and the LNG mandate takes the declared room. A re-seed rolls the book full size
    throughout."""

    from eurogas_nexus.db.models import TraderMandateRecord

    seed = _load()
    book = seed._load_demo_book()
    full = book.planned
    monkeypatch.setattr(book, "planned", lambda number, legacy=False: full(number, legacy=True))
    monkeypatch.setattr(book, "_scale", lambda: type("Old", (), {"lng_mandate_mwh_per_month":
                                                                    book.LEGACY_MANDATE_MWH})())
    _seed_desk(seed, session, SEEDED, 5)
    session.commit()
    old = {row.cargo_id: (row.status, row.energy_gwh)
           for row in session.query(LngCargoRecord) if row.cargo_id.startswith("demo-bk-")}
    assert old and all(60 <= energy <= 70 for _status, energy in old.values())
    assert session.get(TraderMandateRecord, book.MANDATE_ID).max_net_mwh_per_month == 250_000

    monkeypatch.undo()
    later = SEEDED + timedelta(days=20)
    counts = seed.roll_demo_book(session, later)
    session.commit()

    assert "book_kept_edited" not in counts, counts
    rows = {row.cargo_id: row for row in session.query(LngCargoRecord)
            if row.cargo_id.startswith("demo-bk-")}
    slots = {row.cargo_id: row for row in session.query(RegasSlotRecord)}
    advanced = 0
    for cargo_id, row in rows.items():
        cargo = book._cargo_of(cargo_id)
        if cargo_id in old:
            # Finishes at its old size, on its old slot, and keeps moving.
            assert row.energy_gwh == old[cargo_id][1]
            assert float(slots[cargo_id].send_out_gwh_d) == book.LEGACY_SEND_OUT_GWH_D
            assert row.status == book.stage_at(book.planned(cargo.number, legacy=True), later)
            advanced += row.status != old[cargo_id][0]
        else:
            # Written now: full size.
            assert row.energy_gwh == cargo.energy_gwh and cargo.size_class != "legacy"
            assert float(slots[cargo_id].send_out_gwh_d) == cargo.send_out_gwh_d
    assert advanced and any(cargo_id not in old for cargo_id in rows)
    assert any(row.energy_gwh > 900 for row in rows.values())
    mandate = session.get(TraderMandateRecord, book.MANDATE_ID)
    assert mandate.max_net_mwh_per_month == seed.DESK_SCALE.lng_mandate_mwh_per_month


def test_a_three_day_suspend_ages_the_book_in_one_roll_and_a_second_roll_changes_nothing(session):
    """The sandbox was suspended for 3 days 5 hours (processes frozen, then resumed): the one
    roll after it ages every cargo as three daily rolls would have, and agrees with a store
    that stayed up (rolled every 6 hours)."""

    seed = _load()
    _seed_desk(seed, session, SEEDED, 20)
    session.commit()
    resumed = SEEDED + timedelta(days=3, hours=5)
    seed.roll_forward(session, resumed)
    session.commit()
    _check_groups(seed, session, resumed)
    before = _book_state(session)
    again = seed.roll_demo_book(session, resumed)
    session.commit()
    assert not {key: value for key, value in again.items() if value}, again
    assert _book_state(session) == before

    def cargoes(db):
        return {row.cargo_id: (row.status, _aware(row.eta_utc))
                for row in db.query(LngCargoRecord) if row.cargo_id.startswith("demo-bk-")}

    jumped = cargoes(session)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as steady:
        _seed_desk(seed, steady, SEEDED, 20)
        steady.commit()
        at = SEEDED
        while at < resumed:
            at = min(at + timedelta(hours=6), resumed)
            seed.roll_forward(steady, at)
            steady.commit()
        assert cargoes(steady) == jumped
