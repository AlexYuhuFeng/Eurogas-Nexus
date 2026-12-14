"""Seed a fictional demo trading desk for sales demonstrations and user training.

Everything this writes is invented: the firm (Northwind Gas Trading), its counterparties
(Aldermoor Energy, Nordvik Petroleum, Rhinmark Handel), contracts, trades, deliveries and
LNG terminal terms. No real company appears, so no real firm is ever shown in breach.

Prices are written as simulated (``DEMO_Sim``, ``metadata.simulated = true``). They value
positions, credit and mandates only when the operator also sets
``EUROGAS_NEXUS_DEMO_MARKS=true``, and every such response then warns that its marks are
demo prices (AGENTS.md rule 17). The script refuses to run where simulated sources are not
allowed (trial and release environments).

Credit limits are not typed in: the script values the demo book with the same credit
function the API uses and sizes each limit from that, so on whatever day it runs risk sees
one comfortable line, one on watch and one breach with a stated cause.

A demo "working day" also needs a market around the book: the script loads the shipped NWE
reference network (real ENTSOG reference metadata, ``eurogas_nexus.reference_data``) and
writes 400 gas days of simulated pipeline landings, storage and LNG, a week of simulated
flows at map points, a month of simulated power-system fundamentals (load and generation,
never a power price) and 400 days of simulated month-ahead history. Their shapes come from
``demo_profiles.json`` (monthly or hourly means of public series, see
``build_demo_profiles.py``); every row is ``DEMO_Sim`` with ``metadata.simulated = true``
where the table has metadata.

Usage (local PostgreSQL or SQLite runtime store, migrations already applied):

    RUNTIME_STORE_DATABASE_URL=... python scripts/demo/seed_demo_desk.py

Re-running replaces the demo rows (ids start with ``demo-`` or belong to the demo
counterparties). A re-seed REPLACES the demo desk: a tester's row that depends on a demo row
cannot outlive it. So it also removes, whatever their id prefix, the contracts a tester made
under a demo master agreement (or naming a demo cargo, ``kind_terms.lng_cargo_id``), with
their revisions, terms, documents, capacity, nominations, deliveries, hedge bands and alerts,
and the hedges, slots and decisions a tester recorded on a demo cargo; the revisions of a demo
contract go too. PostgreSQL restricts those deletes (``fk_upstream_contract_revision_contract``,
``fk_upstream_contract_master``). The output lists what was removed (count per table, and the
ids). A tester's row that depends on no demo row is untouched.

``--roll-forward`` only appends what a paused server missed (``roll_forward``): the series
end at the current gas day again, and nothing stored, including testers' edits, is
rewritten. ``--now`` overrides the clock for rehearsals and tests.
"""

from __future__ import annotations

import json
import math
import random
import sys
import time
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import or_

from eurogas_nexus.application import simulated_tariffs as _simulated_tariffs
from eurogas_nexus.application.pipeline_supply import LANDING_POINTS
from eurogas_nexus.application.position_inputs import gas_year_window
from eurogas_nexus.core.config import simulated_sources_allowed
from eurogas_nexus.db.models import (
    ContractDeliveryRecord,
    CreditLineRecord,
    FlowObservationRecord,
    FxObservationRecord,
    HedgeApprovalRecord,
    InterestRateObservationRecord,
    LngTerminalTermsRecord,
    MarketObservationRecord,
    MarketQuoteRecord,
    MarketTradeRecord,
    RemitUmmRecord,
    RouteCandidateRecord,
    ScreenOrderObservationRecord,
    TraderMandateRecord,
    TradingBookRecord,
    TsoTariffRecord,
    UpstreamResourceContractRecord,
)
from eurogas_nexus.db.models.lng_positions import LngCargoRecord
from eurogas_nexus.db.models.observation import LngObservationRecord, StorageObservationRecord
from eurogas_nexus.db.models.power import PowerObservationRecord
from eurogas_nexus.db.session import get_session_factory
from eurogas_nexus.domain.market.gas_day import gas_day_start_utc
from eurogas_nexus.domain.risk.limits import CounterpartyLeg, CreditLine, credit_exposure
from eurogas_nexus.reference_data.network_bundle import seed_reference_bundle

SOURCE = "DEMO_Sim"
#: Rows deleted per statement (and committed) by :func:`_delete_in_batches`.
#:
#: The clear runs against a live demo store: the continuous feed leaves hundreds of
#: thousands to millions of simulated quotes, and ``get_engine`` gives pg8000 a socket
#: ``timeout`` of 5 s that applies to every statement, not only the connect. One
#: ``DELETE`` of that table outlives it (``TimeoutError: timed out``) and the demo start
#: fails; a bounded batch stays far inside it and releases its row locks at each commit.
CLEAR_BATCH_ROWS = 5_000
#: Advisory lock key held while the seed clears ("EGNS"). The demo exchange feed checks the
#: same key before writing, so a feed left running by a previous start (or a re-seed by hand
#: on a live demo) does not add simulated quotes while the clear is walking the table.
#: ``scripts/demo/exchange_feed.py`` holds the matching ``SEED_LOCK``.
SEED_CLEAR_LOCK = 0x45474E53


def _log(message: str) -> None:
    print(f"[demo-seed] {message}", flush=True)


def _delete_in_batches(session, model, condition, *, batch_size: int = CLEAR_BATCH_ROWS,
                       log=None) -> int:
    """Delete the rows of ``model`` matching ``condition`` in bounded, committed batches.

    PostgreSQL is walked by ``ctid``: each statement deletes at most ``batch_size`` rows
    found by a ``SELECT ctid ... LIMIT batch_size``, so no statement carries the whole
    table's work and each commit releases the row locks it took. Other dialects (SQLite)
    walk the primary-key index in ranges. Only rows matching ``condition`` are removed.

    Each batch is committed as it goes. The caller must not hold uncommitted writes it
    needs to keep together with the clear: a failure leaves the earlier batches deleted
    and the retry (the next start) deletes the rest and re-seeds. Returns the rows removed.
    """

    from sqlalchemy import and_, literal_column, select

    table = model.__table__
    log = _log if log is None else log
    started = time.monotonic()
    total = batches = 0
    if session.get_bind().dialect.name == "postgresql":
        while True:
            batch = (
                select(literal_column("ctid"))
                .select_from(table)
                .where(condition)
                .limit(batch_size)
            )
            removed = session.execute(
                table.delete().where(literal_column("ctid").in_(batch))
            ).rowcount
            session.commit()
            if removed <= 0:
                break
            total += removed
            batches += 1
            if batches % 10 == 0:
                log(
                    f"{table.name}: {total:,} rows deleted in {batches} batches "
                    f"({time.monotonic() - started:.1f}s)"
                )
            if removed < batch_size:
                break  # the batch found every remaining match; no empty scan needed
    else:
        keys = list(table.primary_key.columns)
        if len(keys) != 1:
            raise ValueError(f"{table.name}: batched clear needs a single-column primary key")
        key = keys[0]
        after = None
        while True:
            filters = [condition] if after is None else [condition, key > after]
            found = list(
                session.execute(
                    select(key).select_from(table).where(and_(*filters))
                    .order_by(key).limit(batch_size)
                ).scalars()
            )
            if not found:
                break
            last = found[-1]
            if after is None:
                delete = table.delete().where(and_(condition, key <= last))
            else:
                delete = table.delete().where(and_(condition, key > after, key <= last))
            removed = session.execute(delete).rowcount
            session.commit()
            total += removed
            batches += 1
            after = last
            if batches % 10 == 0:
                log(
                    f"{table.name}: {total:,} rows deleted in {batches} batches "
                    f"({time.monotonic() - started:.1f}s)"
                )
            if len(found) < batch_size:
                break
    if total:
        log(
            f"{table.name}: {total:,} rows removed in {batches} batches "
            f"({time.monotonic() - started:.1f}s)"
        )
    return total


@contextmanager
def _seed_clear_lock(session):
    """Hold the seed/clear advisory lock so a live demo feed pauses while rows are removed.

    The demo start runs the seed before it starts the feed, so this matters only when a feed
    from an earlier start (or a by-hand re-seed of a serving demo) is still writing. The lock
    is database-wide, so it needs no schema/search path; SQLite is skipped (one writer).
    """

    from sqlalchemy import text

    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    if engine.dialect.name != "postgresql":
        yield
        return
    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        deadline = time.monotonic() + 120
        while not connection.execute(
            text("select pg_try_advisory_lock(:key)"), {"key": SEED_CLEAR_LOCK}
        ).scalar():
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    "another demo seed is clearing the store; gave up after 120s"
                )
            time.sleep(0.5)
        try:
            yield
        finally:
            connection.execute(
                text("select pg_advisory_unlock(:key)"), {"key": SEED_CLEAR_LOCK}
            )
    finally:
        connection.close()


#: The simulated tables a live feed or a long roll-forward leaves large, and the filter that
#: keeps every other source's rows. ``_clear`` empties these in bounded batches; the rest of
#: the demo rows are small and keep the single-statement clear.
_BATCHED_CLEAR = (
    (MarketQuoteRecord, MarketQuoteRecord.source_system == SOURCE),
    (MarketTradeRecord, MarketTradeRecord.source_system == SOURCE),
    (MarketObservationRecord, MarketObservationRecord.source_system == SOURCE),
    (FlowObservationRecord, FlowObservationRecord.source_system == SOURCE),
    (StorageObservationRecord, StorageObservationRecord.source_system == SOURCE),
    (LngObservationRecord, LngObservationRecord.source_system == SOURCE),
    (PowerObservationRecord, PowerObservationRecord.source_system == SOURCE),
    (FxObservationRecord, FxObservationRecord.source_system == SOURCE),
    (InterestRateObservationRecord, InterestRateObservationRecord.source_system == SOURCE),
)
PROFILES = Path(__file__).with_name("demo_profiles.json")
HISTORY_DAYS = 400  # more than a gas year, so the balance has a seasonal normal
#: Storage keeps six gas years and the current one, so the storage read draws its five-year
#: range from simulated history on the demo desk (CP-04); still marked simulated, and removed
#: per country once real GIE rows cover it (``retire_simulated_series``).
STORAGE_HISTORY_DAYS = 7 * 365
MAP_FLOW_DAYS = 7
POWER_DAYS = 31
#: The operator note every seeded contract carries (an older volume holds the legacy text).
CONTRACT_NOTE = "Term supply contract."
LEGACY_CONTRACT_NOTE = "Demo contract (fictional)"
#: Desk names of the two books, for names built from a book (assumption sets).
BOOK_LABELS = {"demo-uk-nbp": "UK NBP", "demo-nl-ttf": "NL TTF"}
STORAGE_NAMES = {
    "BE": "Belgium", "DE": "Germany", "DK": "Denmark", "FR": "France", "NL": "Netherlands",
    "EU": "EU total",
}
# ----------------------------------------------------------------- the desk's declared scale


class DeskScale:
    """How large the demo desk is: stated here once, read by the seed, the rolling LNG book
    (``demo_book.py``) and the check that pins it (``tests/api/test_demo_desk_scale.py``).

    Two gas traders (an NBP and a TTF book) keep a two-person book: hub contracts from tens
    of thousands of therms a day to a few GWh/d and at most a few TWh open, credit lines and
    their mandates sized to it (acceptance 2026-12-03, finding 3: the tester had read a
    utility's book). The LNG desk beside them handles full-size cargoes (owner, 2026-12-14:
    "Yeah, you can scale it up"): a standard carrier of 145,000 to 174,000 m3 (0.94 to 1.13
    TWh at the product's 6.5 MWh a m3, ``units.DESK_ASSUMED_LNG_MWH_PER_M3``) about every ten
    days, with a small-scale cargo in the mix (the product serves small-scale too), each
    sent out over about two weeks at its slot's rate, and a mandate with room for
    a month's programme and one more standard cargo, so a full-size cargo is placed by hub
    sales within the mandate, not left to cash-out. The simulated hub depth
    (``demo_market.DEPTH_GWH_D``: TTF 150 GWh/d prompt) takes a cargo's send-out rate.

    A plain class (read-only by convention): this script is loaded from its file, where a
    dataclass cannot resolve its own module.
    """

    #: Gas traders' hub contracts, MWh/d: ten thousand therms a day to 5 GWh/d.
    contract_mwh_d: tuple[float, float] = (10_000 / 34.1214, 5_000.0)
    #: Gas traders' hub position today across both books, MWh/d, at most.
    hub_position_mwh_d: float = 6_000.0
    #: Gas traders' books open at most (gross over hubs and months), MWh.
    gas_books_open_mwh: float = 3_000_000.0
    #: A credit line at most (in its currency); the lines are sized from the valued book.
    credit_limit: float = 5_000_000.0
    #: The LNG programme: one cargo about every this many days (three a month).
    cargo_spacing_days: int = 10
    #: A standard carrier and a small-scale one, m3 of LNG.
    standard_cargo_m3: tuple[float, float] = (145_000.0, 174_000.0)
    small_scale_cargo_m3: tuple[float, float] = (9_000.0, 10_600.0)
    #: Every this-many-th cargo of the programme is small-scale (cargo ``n`` with
    #: ``n % small_scale_every == small_scale_every - 1``): one or two in the book at a time.
    small_scale_every: int = 6
    #: MWh per m3 of LNG: the product's factor (``units.DESK_ASSUMED_LNG_MWH_PER_M3``).
    lng_mwh_per_m3: float = 6.5
    #: A programme slot's send-out rate, GWh a gas day: a standard cargo over 12 to 15 gas
    #: days, a small-scale one over 11 to 13, longer than the spacing (ten days, a day either
    #: way), so one cargo is always sending out.
    send_out_gwh_d: float = 80.0
    small_scale_send_out_gwh_d: float = 5.4
    #: What each demo terminal can send out on one gas day, GWh: two slots overlapping at
    #: one terminal (two of every three cargoes land at Rotterdam, ten days apart) stay
    #: inside it.
    terminal_send_out_gwh_d: tuple[tuple[str, float], ...] = (
        ("Rotterdam terminal", 480.0),
        ("Zeebrugge terminal", 330.0),
    )
    #: The LNG desk's mandate, net MWh a delivery month: three of the largest standard
    #: cargoes and one more (an added cargo the desk is asked about).
    lng_mandate_mwh_per_month: float = 4 * 174_000.0 * 6.5


DESK_SCALE = DeskScale()

HORIZON_MONTHS = 38  # covers the 36-month risk horizon from any day of the month
CREDIT_HORIZON_MONTHS = 36

# Fictional desk: (id, name, point, hub, MWh/d, price, currency, gas year, book, counterparty)
CONTRACTS = (
    (
        "demo-haldor-24",
        "Haldor supply (Easington)",
        "NBP Easington",
        "NBP",
        2_400.0,
        29.50,
        "GBP",
        "open",
        "demo-uk-nbp",
        "NVK",
    ),
    (
        "demo-brae-10",
        "Brae North supply (St Fergus)",
        "NBP St Fergus",
        "NBP",
        1_000.0,
        30.20,
        "GBP",
        "current",
        "demo-uk-nbp",
        "ALD",
    ),
    (
        "demo-kestrel-18",
        "Kestrel supply (TTF)",
        "TTF",
        "TTF",
        1_800.0,
        36.80,
        "EUR",
        "current",
        "demo-nl-ttf",
        "RHM",
    ),
)

# Counterparty: (id, name, legal entity, rating, currency, target utilisation, collateral, why)
COUNTERPARTIES = (
    (
        "ALD",
        "Aldermoor Energy plc",
        "NWG-UK",
        "BBB+",
        "GBP",
        0.55,
        0.0,
        "comfortable: short fixed-term supply, sales netted against it",
    ),
    (
        "NVK",
        "Nordvik Petroleum ASA",
        "NWG-UK",
        "AA-",
        "GBP",
        0.86,
        0.0,
        "on watch: large evergreen supply bought well below the curve",
    ),
    (
        "RHM",
        "Rhinmark Handel GmbH",
        "NWG-NL",
        "BBB",
        "EUR",
        1.12,
        200_000.0,
        "breach: the TTF curve rallied after the line was set; a 200k letter of credit is held",
    ),
)


def _month_start(day: date, offset: int) -> date:
    month = day.month - 1 + offset
    return date(day.year + month // 12, month % 12 + 1, 1)


#: Every hub the board lists gets a simulated curve and month-ahead history, so the board, the
#: spreads, the answer bar and the reports have a complete demo market. Invented levels: TTF as
#: the reference, the others at plausible (made-up) premiums or discounts to it, NBP in GBP.
#: Marked simulated like every DEMO_Sim row; a real row replaces only the simulated close of
#: its own hub, product and day.
#: (hub, currency, base per MWh, winter swing)
DEMO_HUB_CURVES: tuple[tuple[str, str, float, float], ...] = (
    ("TTF", "EUR", 38.0, 2.4),
    ("NBP", "GBP", 33.6, 2.1),
    ("THE", "EUR", 38.7, 2.6),
    ("PEG", "EUR", 38.4, 2.5),
    ("ZTP", "EUR", 37.8, 2.4),
    ("PSV", "EUR", 40.2, 2.2),
    ("CEGH", "EUR", 40.6, 2.7),
    ("PVB", "EUR", 39.5, 1.9),
    # The Danish hub once: ETF is its code, GTF (the OTC name) an alias of it.
    ("ETF", "EUR", 38.5, 2.5),
)
DEMO_PRICE_HUBS: tuple[tuple[str, str], ...] = tuple((hub, cur) for hub, cur, *_ in DEMO_HUB_CURVES)
_CURVE_SHAPE = {hub: (base, swing) for hub, _, base, swing in DEMO_HUB_CURVES}
ORIGINAL_DEMO_HUBS = frozenset({"TTF", "NBP"})


def _curve_price(hub: str, month: date) -> float:
    """A smooth winter-premium shape; invented, never a market price.

    A shape, not a curve on a day: the curve on a day is this shape (with the month-on-month
    drift) moved to that day's month-ahead close (:func:`_anchored_curve`).
    """

    base, swing = _CURVE_SHAPE[hub]
    season = math.cos((month.month - 1) / 12 * 2 * math.pi)  # +1 in January, -1 in July
    return round(base + swing * season, 3)


#: The demo curve's month-on-month slope, as a share of the hub's base price: a gentle
#: backwardation, so two deliveries in the same season a year apart are not the same price
#: (QA-T-02). Deterministic: the same day seeds the same curve.
CURVE_DRIFT_PER_MONTH = -0.0015


def _forward_curve_price(hub: str, month: date, offset: int) -> float:
    """The seasonal curve ``offset`` months forward, with the month-on-month drift; invented."""

    base, _ = _CURVE_SHAPE[hub]
    return round(_curve_price(hub, month) + base * CURVE_DRIFT_PER_MONTH * offset, 3)


def _gas_year_label(kind: str, today: date) -> str:
    current = today.year if today.month >= 10 else today.year - 1
    if kind == "open":
        return f"{current - 1}+"
    return f"{current}/{(current + 1) % 100:02d}"


#: A cross-border position for the demo map and the route pricing: gas bought at TTF and sold
#: at NBP through BBL, the one TTF -> NBP crossing (GTS exit at Balgzand, BBL forward flow,
#: National Gas entry at Bacton). Fictional, like the rest of the desk.
CROSS_BORDER_CONTRACT = "demo-kestrel-uk-6"
#: The Kestrel UK leg is bought from the same seller as Kestrel supply (TTF).
CROSS_BORDER_COUNTERPARTY = "RHM"
CROSS_BORDER_ROUTE = "demo-route-ttf-nbp-bbl"
#: Simulated tariffs: one list and one retirement rule, owned by
#: ``application/simulated_tariffs.py`` (labelled SIMULATOR_ONLY, retired once a published or
#: reviewed row names the same leg).
SIMULATED_TARIFF_DOCUMENT = _simulated_tariffs.SIMULATED_TARIFF_DOCUMENT
SIMULATED_TARIFFS = _simulated_tariffs.SIMULATED_TARIFF_LEGS


#: Simulated market LNG vessels, so the vessel layer and its link to terminal send-out can be
#: shown without a licensed feed. ``Kpler_Sim``: the simulated twin of the licensed family, so
#: they follow the same entitlement as real vessels and carry the simulated mark; removed by
#: ``retire_simulated_series`` once a real vessel feed delivers. Names and voyages fictional.
SIMULATED_VESSEL_SOURCE = "Kpler_Sim"
SIMULATED_VESSELS = (
    # id, vessel, load port, (lat, lon), terminal, country, (lat, lon), now (lat, lon), days to ETA
    ("demo-vsl-1", "Aurora Venture", "Sabine Pass", (29.73, -93.87), "Gate Terminal", "NL",
     (51.96, 4.04), (46.9, -14.2), 3),
    ("demo-vsl-2", "Borealis Star", "Hammerfest", (70.67, 23.68), "Eemshaven", "NL",
     (53.45, 6.83), (62.4, 4.1), 2),
    ("demo-vsl-3", "Cassiopeia Spirit", "Ras Laffan", (25.90, 51.55), "Zeebrugge LNG", "BE",
     (51.33, 3.20), (36.1, -9.6), 5),
    ("demo-vsl-4", "Dorado Pioneer", "Corpus Christi", (27.80, -97.40), "Isle of Grain", "GB",
     (51.44, 0.72), (49.2, -6.9), 1),
    ("demo-vsl-5", "Eridanus Grace", "Bonny", (4.42, 7.15), "Dunkerque LNG", "FR",
     (51.03, 2.21), (43.6, -10.4), 4),
)


def _seed_simulated_vessels(session, now: datetime) -> None:
    for cid, vessel, port, load, terminal, country, dest, here, days in SIMULATED_VESSELS:
        departed = now - timedelta(days=12 - days)
        midway = ((load[0] + here[0]) / 2, (load[1] + here[1]) / 2)
        session.add(
            LngCargoRecord(
                cargo_id=cid,
                vessel_name=vessel,
                vessel_imo=None,
                status="laden",
                load_port=port,
                load_country=None,
                load_lat=load[0],
                load_lon=load[1],
                departed_at_utc=departed,
                destination_terminal=terminal,
                destination_country=country,
                destination_lat=dest[0],
                destination_lon=dest[1],
                eta_utc=now + timedelta(days=days),
                position_lat=here[0],
                position_lon=here[1],
                position_at_utc=now - timedelta(hours=2),
                track=[
                    [load[1], load[0], departed.isoformat()],
                    [midway[1], midway[0], (departed + (now - departed) / 2).isoformat()],
                    [here[1], here[0], (now - timedelta(hours=2)).isoformat()],
                ],
                volume_m3=170_000.0,
                energy_gwh=1_150.0,
                book_id=None,
                source_system=SIMULATED_VESSEL_SOURCE,
                source_reference="demo:simulated-vessel",
                updated_at_utc=now,
            )
        )


def _purge(session, report: dict[str, list[str]], label: str, model, key, condition) -> None:
    """Delete the rows of ``model`` matching ``condition``; record their ``key`` values."""

    keys = [str(value) for (value,) in session.query(key).filter(condition)]
    if not keys:
        return
    session.query(model).filter(condition).delete(synchronize_session=False)
    report.setdefault(label, []).extend(keys)


def _demo_contract_ids(session) -> set[str]:
    """Every contract id the re-seed replaces: the desk's own, the typed ones, the LNG book's."""

    prefix = f"{_load_demo_book().PREFIX}%"
    ids = {row[0] for row in CONTRACTS} | {CROSS_BORDER_CONTRACT} | set(TYPED_DEMO_CONTRACTS)
    ids |= {
        cid for (cid,) in session.query(UpstreamResourceContractRecord.contract_id).filter(
            UpstreamResourceContractRecord.contract_id.like(prefix)
        )
    }
    return ids


def _demo_cargo_ids(session) -> set[str]:
    """Every cargo id the re-seed replaces: the D1 case, the simulated vessels, the book."""

    prefix = f"{_load_demo_book().PREFIX}%"
    ids = set(D1_CARGOES)
    ids |= {
        cid for (cid,) in session.query(LngCargoRecord.cargo_id).filter(
            (LngCargoRecord.source_system == SIMULATED_VESSEL_SOURCE)
            | LngCargoRecord.cargo_id.like(prefix)
        )
    }
    return ids


def _contracts_depending_on(session, replaced: set[str], cargoes: set[str]) -> list[set[str]]:
    """The contracts that cannot outlive the demo rows being replaced, deepest level last.

    A contract depends on a demo row when its master agreement is one (``master_contract_id``,
    a RESTRICT foreign key), or when it names a demo cargo (``kind_terms.lng_cargo_id``, no
    foreign key, but the cargo it names is replaced). The relation is followed transitively
    (a confirmation of a confirmation). Level 0 holds the direct dependants; a deleter
    removes the last level first. Contracts that are themselves demo rows are not listed.
    """

    rows = {
        cid: (master, terms)
        for cid, master, terms in session.query(
            UpstreamResourceContractRecord.contract_id,
            UpstreamResourceContractRecord.master_contract_id,
            UpstreamResourceContractRecord.kind_terms,
        )
    }
    dependent: dict[str, int] = {}
    level = 0
    frontier = set(replaced)
    while True:
        found = {
            cid for cid, (master, terms) in rows.items()
            if cid not in replaced and cid not in dependent and (
                master in frontier
                or (level == 0 and isinstance(terms, dict) and terms.get("lng_cargo_id") in cargoes)
            )
        }
        if not found:
            return [
                {cid for cid, depth in dependent.items() if depth == d}
                for d in range(level)
            ]
        dependent.update({cid: level for cid in found})
        frontier = found
        level += 1


def _clear_contract_dependants(
    session, report: dict[str, list[str]], cargoes: set[str]
) -> None:
    """Remove what PostgreSQL or the product ties to a demo contract, so its delete succeeds.

    ``upstream_contract_revisions.contract_id`` and the contracts' ``master_contract_id``
    are RESTRICT foreign keys: a revision of a demo contract, or a contract a tester made
    under a demo master (or one naming a demo cargo), blocks the delete (2026-12-14: a tester's
    LNG cargo contract under ``demo-mspa-atlantic`` kept the demo down for ten minutes). The
    re-seed replaces the desk, so those go with it, whatever their id prefix, deepest first,
    with the rows that name them by id (terms, documents, capacity, nominations, deliveries,
    hedge bands, obligations, alerts, change requests). ``report`` records what was removed.
    """

    from eurogas_nexus.db.models import (
        BeachDailyQuantityRecord,
        CapacityBookingRecord,
        CapacityProfileRecord,
        ChangeRequestRecord,
        ContractDocumentRecord,
        ContractTermRecord,
        GasDayDelegationRecord,
        GasDayNominationEventRecord,
        GasDayScheduleLineRecord,
        LngDeliveryObligationRecord,
        MonitoringAlertRecord,
        PipelineSupplyRecord,
        UpstreamContractRevisionRecord,
    )

    replaced = _demo_contract_ids(session)
    levels = _contracts_depending_on(session, replaced, cargoes)
    tester = set().union(*levels) if levels else set()
    # Revisions are append-only evidence of a contract; the contract goes, so they go.
    _purge(session, report, "upstream_contract_revisions",
           UpstreamContractRevisionRecord,
           UpstreamContractRevisionRecord.contract_revision_id,
           UpstreamContractRevisionRecord.contract_id.in_(replaced | tester))
    if not tester:
        return
    ids = sorted(tester)
    refs = [f"contract:{cid}" for cid in ids]
    for label, model, key, condition in (
        ("contract_terms", ContractTermRecord, ContractTermRecord.contract_id,
         ContractTermRecord.contract_id.in_(ids)),
        ("contract_documents", ContractDocumentRecord, ContractDocumentRecord.contract_id,
         ContractDocumentRecord.contract_id.in_(ids)),
        ("capacity_profiles", CapacityProfileRecord, CapacityProfileRecord.contract_id,
         CapacityProfileRecord.contract_id.in_(ids)),
        ("capacity_bookings", CapacityBookingRecord, CapacityBookingRecord.booking_id,
         CapacityBookingRecord.contract_id.in_(ids)),
        ("gas_day_schedule_lines", GasDayScheduleLineRecord, GasDayScheduleLineRecord.contract_id,
         GasDayScheduleLineRecord.contract_id.in_(ids)),
        ("gas_day_nomination_events", GasDayNominationEventRecord,
         GasDayNominationEventRecord.line_ref,
         GasDayNominationEventRecord.line_ref.in_(refs)),
        ("gas_day_delegations", GasDayDelegationRecord, GasDayDelegationRecord.line_ref,
         GasDayDelegationRecord.line_ref.in_(refs)),
        ("beach_daily_quantities", BeachDailyQuantityRecord, BeachDailyQuantityRecord.contract_id,
         BeachDailyQuantityRecord.contract_id.in_(ids)),
        ("contract_daily_deliveries", ContractDeliveryRecord, ContractDeliveryRecord.contract_id,
         ContractDeliveryRecord.contract_id.in_(ids)),
        ("hedge_approvals", HedgeApprovalRecord, HedgeApprovalRecord.contract_id,
         HedgeApprovalRecord.contract_id.in_(ids)),
        ("lng_delivery_obligations", LngDeliveryObligationRecord,
         LngDeliveryObligationRecord.obligation_id,
         LngDeliveryObligationRecord.contract_id.in_(ids)),
        ("pipeline_supplies", PipelineSupplyRecord, PipelineSupplyRecord.supply_id,
         PipelineSupplyRecord.contract_id.in_(ids)),
        ("change_requests", ChangeRequestRecord, ChangeRequestRecord.change_id,
         ChangeRequestRecord.resource.in_([f"hedge_approval:{cid}" for cid in ids])),
        ("monitoring_alerts", MonitoringAlertRecord, MonitoringAlertRecord.alert_id,
         (MonitoringAlertRecord.entity_type == "contract_delivery")
         & or_(*(MonitoringAlertRecord.entity_id.like(f"{cid}:%") for cid in ids))),
    ):
        _purge(session, report, label, model, key, condition)
    # Their own dependants first (deepest level), then the contracts themselves.
    for contracts in reversed(levels):
        session.query(UpstreamResourceContractRecord).filter(
            UpstreamResourceContractRecord.contract_id.in_(sorted(contracts))
        ).delete(synchronize_session=False)
    report["contracts"] = ids


def _clear_cargo_dependants(session, report: dict[str, list[str]], cargoes: set[str]) -> None:
    """Remove the rows that name a demo cargo and that the book's own clear does not reach.

    No foreign key, but a hedge, a slot, voyage terms, a disruption decision or an alert of a
    cargo that is replaced would name a cargo that no longer exists. The demo rows of these
    tables are already gone, so what is left was made by a tester.
    """

    from eurogas_nexus.db.models import (
        LngCargoHedgeRecord,
        LngDisruptionDecisionRecord,
        LngVoyageTermsRecord,
        MonitoringAlertRecord,
        RegasSlotRecord,
    )

    if not cargoes:
        return
    ids = sorted(cargoes)
    for label, model, key, condition in (
        ("lng_cargo_hedges", LngCargoHedgeRecord, LngCargoHedgeRecord.link_id,
         LngCargoHedgeRecord.cargo_id.in_(ids)),
        ("regas_slots", RegasSlotRecord, RegasSlotRecord.slot_id,
         RegasSlotRecord.cargo_id.in_(ids)),
        ("lng_voyage_terms", LngVoyageTermsRecord, LngVoyageTermsRecord.cargo_id,
         LngVoyageTermsRecord.cargo_id.in_(ids)),
        ("lng_disruption_decisions", LngDisruptionDecisionRecord,
         LngDisruptionDecisionRecord.cargo_id,
         LngDisruptionDecisionRecord.cargo_id.in_(ids)),
        ("monitoring_alerts", MonitoringAlertRecord, MonitoringAlertRecord.alert_id,
         (MonitoringAlertRecord.entity_type == "lng_cargo")
         & MonitoringAlertRecord.entity_id.in_(ids)),
    ):
        _purge(session, report, label, model, key, condition)



def _clear(session) -> None:
    """Remove the demo rows, in bounded batches for the tables a live feed fills.

    A re-seed can run against a store the continuous feed has filled with millions of
    simulated quotes. One ``DELETE`` of that table outlives the engine's 5 s pg8000 socket
    timeout and the start fails (2026-11-26); :func:`_delete_in_batches` commits a bounded
    batch at a time instead. The feed pauses on :data:`SEED_CLEAR_LOCK` while this runs.

    The batched deletes commit per batch, so the caller must not hold uncommitted writes
    here; only rows of the simulated sources are removed, exactly as before.

    Policy: a re-seed REPLACES the demo desk, so a tester's row that depends on a demo row
    cannot outlive it and is removed with it, whatever its id prefix (see the module
    docstring). What was removed beyond the demo rows is left in
    ``session.info["demo_reseed_removed"]`` (table -> ids) for the caller to print.
    """

    report: dict[str, list[str]] = {}
    session.info["demo_reseed_removed"] = report
    with _seed_clear_lock(session):
        for model, condition in _BATCHED_CLEAR:
            _delete_in_batches(session, model, condition)

        cargoes = _demo_cargo_ids(session)
        # First: what a tester made that depends on a demo contract or cargo, before any
        # demo contract is deleted (the foreign keys restrict it).
        _clear_contract_dependants(session, report, cargoes)
        clear_lng_disruption_case(session)
        _load_demo_book().clear_book(session)  # the LNG book is written again from its date
        _clear_cargo_dependants(session, report, cargoes)
        ids = [row[0] for row in CONTRACTS] + [CROSS_BORDER_CONTRACT]
        _clear_demo_beach(session)
        # Confirmations before their master (the master is restricted while one names it).
        session.query(UpstreamResourceContractRecord).filter(
            UpstreamResourceContractRecord.master_contract_id.in_(TYPED_DEMO_CONTRACTS)
        ).delete(synchronize_session=False)
        session.query(UpstreamResourceContractRecord).filter(
            UpstreamResourceContractRecord.contract_id.in_(TYPED_DEMO_CONTRACTS)
        ).delete(synchronize_session=False)
        session.query(LngCargoRecord).filter(
            LngCargoRecord.source_system == SIMULATED_VESSEL_SOURCE
        ).delete(synchronize_session=False)
        session.query(TsoTariffRecord).filter(
            TsoTariffRecord.document_id == SIMULATED_TARIFF_DOCUMENT
        ).delete(synchronize_session=False)
        session.query(ContractDeliveryRecord).filter(
            ContractDeliveryRecord.contract_id.in_(ids)
        ).delete(synchronize_session=False)
        session.query(UpstreamResourceContractRecord).filter(
            UpstreamResourceContractRecord.contract_id.in_(ids)
        ).delete(synchronize_session=False)
        session.query(ScreenOrderObservationRecord).filter(
            ScreenOrderObservationRecord.order_observation_id.like("demo-%")
        ).delete(synchronize_session=False)
        session.query(HedgeApprovalRecord).filter(HedgeApprovalRecord.contract_id.in_(ids)).delete(
            synchronize_session=False
        )
        session.query(CreditLineRecord).filter(
            CreditLineRecord.counterparty_id.in_([row[0] for row in COUNTERPARTIES])
        ).delete(synchronize_session=False)
        session.query(TraderMandateRecord).filter(
            TraderMandateRecord.mandate_id.like("DEMO-%")
        ).delete(synchronize_session=False)
        session.query(TradingBookRecord).filter(TradingBookRecord.book_id.like("demo-%")).delete(
            synchronize_session=False
        )
        session.query(RemitUmmRecord).filter(RemitUmmRecord.source_system == "DEMO").delete(
            synchronize_session=False
        )
        session.query(LngTerminalTermsRecord).filter(
            LngTerminalTermsRecord.terminal_id.like("demo-%")
        ).delete(synchronize_session=False)
        session.query(RouteCandidateRecord).filter(
            RouteCandidateRecord.route_id.like("demo-%")
        ).delete(synchronize_session=False)
        from eurogas_nexus.db.models import (
            AssumptionSetRecord,
            AssumptionSetVersionRecord,
            AssumptionValueRecord,
            StorageFacilityMasterRecord,
            StorageInventoryObservationRecord,
        )

        # The storage's simulated stock levels go before it: PostgreSQL holds a facility that
        # a level names, and a re-seed that deleted the facility first failed there. A level
        # a tester recorded is kept (seed_demo_storage_stock), and the facility with it.
        levels = session.query(StorageInventoryObservationRecord).filter(
            StorageInventoryObservationRecord.facility_id == DEMO_STORAGE_ID
        )
        levels.filter(StorageInventoryObservationRecord.source_system == SOURCE).delete(
            synchronize_session=False
        )
        if levels.first() is None:
            session.query(StorageFacilityMasterRecord).filter(
                StorageFacilityMasterRecord.facility_id == DEMO_STORAGE_ID
            ).delete(synchronize_session=False)
        versions = [
            version_id
            for (version_id,) in session.query(AssumptionSetVersionRecord.version_id).filter(
                AssumptionSetVersionRecord.set_id == DEMO_ASSUMPTION_SET_ID
            )
        ]
        if versions:
            session.query(AssumptionValueRecord).filter(
                AssumptionValueRecord.version_id.in_(versions)
            ).delete(synchronize_session=False)
        session.query(AssumptionSetVersionRecord).filter(
            AssumptionSetVersionRecord.set_id == DEMO_ASSUMPTION_SET_ID
        ).delete(synchronize_session=False)
        session.query(AssumptionSetRecord).filter(
            AssumptionSetRecord.set_id == DEMO_ASSUMPTION_SET_ID
        ).delete(synchronize_session=False)



def _native(hub: str, price_per_mwh: float) -> dict:
    """The quote as the desk reads it, kept beside the stored per-MWh price.

    A real NBP feed quotes pence per therm, and the imports store it per MWh in GBP with the
    native value in the metadata (``ingestion/commodity_settlements.py``); the demo does the
    same, through the unit authority, so a demo row is shaped like a settlement row.
    """

    from eurogas_nexus.domain.market.units import (
        HUB_NATIVE_PRICE_UNIT,
        PRICE_UNITS,
        convert_price,
    )

    native = HUB_NATIVE_PRICE_UNIT.get(hub)
    if not native or native.endswith("/MWh"):
        return {}
    major = PRICE_UNITS[native][0]
    return {"native": {"price": round(convert_price(price_per_mwh, f"{major}/MWh", native), 4),
                       "unit": native}}

def seed(session, now: datetime, history_days: int = HISTORY_DAYS) -> dict[str, dict]:
    """Write the demo desk and return each credit line's sizing, for the caller to print.

    ``history_days`` shortens the daily history (tests); the demo default is a gas year+.
    """

    from eurogas_nexus.domain.market.gas_day import gas_day_label

    rng = random.Random(20261107)
    today = now.date()
    gas_today = date.fromisoformat(gas_day_label(now))
    _clear(session)

    for book_id, name, entity, currency in (
        ("demo-uk-nbp", "UK NBP desk", "NWG-UK", "GBP"),
        ("demo-nl-ttf", "NL TTF desk", "NWG-NL", "EUR"),
    ):
        session.add(
            TradingBookRecord(
                book_id=book_id,
                name=name,
                legal_entity=entity,
                region="europe",
                business="NW Europe gas",
                base_currency=currency,
                active=True,
                updated_by="demo-seed",
                updated_at_utc=now,
            )
        )

    # Prices: 400 days of month-ahead history, then a full monthly curve for the risk horizon
    # anchored to each hub's newest close (its front month is that close).
    ttf_drift: dict[int, float] = {}
    last_closes: dict[str, tuple[float, date]] = {}
    walked: dict[int, dict[str, float]] = {}
    for hub, _currency in DEMO_PRICE_HUBS:
        # A random walk around the seasonal curve; each day's month-ahead is the month after it.
        # The hubs added later walk on their own generator, so the original two (and every
        # series drawn after them) are exactly as before.
        # The others follow TTF's walk with a small basis of their own: hubs move together.
        walk = rng if hub in ORIGINAL_DEMO_HUBS else random.Random(f"demo-walk-{hub}")
        drift = basis = 0.0
        for back in range(history_days, 0, -1):
            front = _month_start(today - timedelta(days=back), 1)
            if hub in ORIGINAL_DEMO_HUBS:
                drift = 0.97 * drift + walk.gauss(0, 0.35)
                if hub == "TTF":
                    ttf_drift[back] = drift
            else:
                basis = 0.9 * basis + walk.gauss(0, 0.05)
                drift = ttf_drift.get(back, 0.0) + basis
            walked.setdefault(back, {})[hub] = _curve_price(hub, front) + drift - back * 0.003
    # Each day's closes are held in the demo market's arbitrage band across hubs, as its board
    # and feed hold them, so the stored settlement close is the price the feed starts the next
    # day from (acceptance 2026-12-03: NBP's close 99.5 p/th against a feed at 105.8).
    market = _demo_market(_load_demo_market())
    # A real price held already puts the whole fresh history, curve and board at its level:
    # there is no stored history to step against, so the factor is taken against the newest
    # walked day and applied to every day (the factor afterwards is about 1).
    if walked:
        factor = _real_level_factor(session, now, reference=walked[min(walked)])
        for day_prices in walked.values():
            for hub in day_prices:
                day_prices[hub] *= factor
    for back in range(history_days, 0, -1):
        day = today - timedelta(days=back)
        for hub, price in _banded_month_ahead(market, day, walked[back]).items():
            last_closes[hub] = (price, day)
            session.add(_history_row(hub, price, day, now - timedelta(days=back)))

    marks: dict[tuple[str, str], float] = {}
    for hub, months in _anchored_curve(last_closes, today).items():
        currency = dict(DEMO_PRICE_HUBS)[hub]
        for first, price in months.items():
            marks[(hub, f"{first.year:04d}-{first.month:02d}")] = price
            session.add(_curve_row(hub, currency, first, price, now, f"demo-{hub}-{first:%Y-%m}"))

    # Demo FX (EUR base), used only with demo marks on; a real ECB fixing always wins.
    for quote, rate in (("GBP", 0.853), ("USD", 1.087)):
        session.add(
            FxObservationRecord(
                observation_id=f"demo-fx-{quote}",
                pair=f"EUR{quote}",
                base_currency="EUR",
                quote_currency=quote,
                rate=rate,
                rate_type="reference",
                value_date=(today - timedelta(days=1)).isoformat(),
                observed_at_utc=now,
                source_system=SOURCE,
                source_reference="demo:fx",
                freshness="daily",
                research_only=True,
            )
        )

    # A daily FX and benchmark-rate history, so a demo price of any day converts at that day's
    # (simulated) rates and a forward month at the derived forward (CP-01); labelled simulated.
    session.add_all(_new_rows_only(session, _demo_rate_rows(now, history_days)))
    # Henry Hub daily spot, simulated, in the demo market's own stream (CP-18): the cargo
    # study's Henry Hub proxy and its HH-against-the-hub history on the demo desk. Retired
    # once EIA rows are held (``_roll_henry_hub``).
    session.add_all(_henry_hub_rows(today, now, history_days, None))

    horizon_end = _month_start(today, CREDIT_HORIZON_MONTHS) - timedelta(days=1)
    legs_by_counterparty: dict[str, list[CounterpartyLeg]] = {row[0]: [] for row in COUNTERPARTIES}
    for cid, name, point, hub, dcq, price, currency, kind, book, cpty in CONTRACTS:
        label = _gas_year_label(kind, today)
        session.add(
            UpstreamResourceContractRecord(
                contract_id=cid,
                contract_name=name,
                resource_type="PIPELINE_IMPORT",
                delivery_point_name=point,
                gas_year=label,
                delivery_quantity_mwh_per_day=dcq,
                contract_price_gbp_mwh=price,
                contract_price_currency=currency,
                settlement_frequency="monthly",
                upstream_payment_lag_days=20,
                screen_sale_cash_lag_days=1,
                delivery_tolerance_pct=5.0,
                nomination_tolerance_pct=2.0,
                tolerance_risk_allowance_gbp_mwh=None,
                annual_financing_rate_pct=5.0,
                owned_entry_capacity_mwh_per_day=dcq * 1.1,
                owned_exit_capacity_mwh_per_day=None,
                allowed_exit_points=[hub],
                eligible_sale_modes=["LOCAL_MARKET_SALE"],
                notes=demo_contract_notes(CONTRACT_NOTE, cpty),
                book_id=book,
                created_at_utc=now,
                updated_at_utc=now,
            )
        )
        first, last = gas_year_window(label, horizon_end)
        legs_by_counterparty[cpty].append(
            CounterpartyLeg(
                cid,
                "supply_contract",
                hub,
                currency,
                first,
                last,
                dcq,
                price,
                open_ended=label.endswith("+"),
            )
        )
        # 90 gas days of nominations and allocations; Haldor under-delivers lately. Only days
        # before the current gas day: between midnight and 06:00 CET the calendar day is the
        # current gas day, whose nomination the demo gas day records against the expected
        # quantity (review round 4: a history row for it read as a +293 % mismatch).
        for back in range(1, 91):
            day = today - timedelta(days=back)
            if day >= gas_today:
                continue
            nominated = dcq * (1 + rng.uniform(-0.04, 0.04))
            allocated = nominated * (1 + rng.gauss(0, 0.01))
            if cid == "demo-haldor-24" and back <= 7:
                allocated = nominated * 0.88
            session.add(
                ContractDeliveryRecord(
                    contract_id=cid,
                    gas_day=day,
                    nominated_mwh=round(nominated, 1),
                    allocated_mwh=None if back == 1 else round(allocated, 1),
                    tso="Transmission operator",
                    point=point,
                    source_system="DEMO",
                    source_reference="demo:deliveries",
                    updated_at_utc=now,
                )
            )

    # Trades: bilateral sales booked in the ETRM against the counterparty's name, and
    # exchange hedges on the demo trader's own account.
    front = datetime.combine(_month_start(today, 1), datetime.min.time(), tzinfo=UTC).replace(
        hour=5
    )

    def trade(oid, provider, account, side, hub, currency, price, mwh, start, days, book,
              linked=None):
        session.add(
            ScreenOrderObservationRecord(
                order_observation_id=oid,
                provider_id=provider,
                venue="ETRM" if provider == "ETRM" else "Exchange",
                account_label=account,
                external_order_id=oid,
                side=side,
                order_type="LIMIT",
                hub=hub,
                product="Month",
                contract_code=f"{hub}-M",
                delivery_start_utc=start,
                delivery_end_utc=start + timedelta(days=days),
                price=price,
                currency=currency,
                unit=f"{currency}/MWh",
                quantity_mwh=mwh,
                filled_quantity_mwh=mwh,
                remaining_quantity_mwh=0,
                status="FILLED",
                observed_at_utc=now - timedelta(days=2),
                source_system=provider,
                source_reference="demo",
                linked_strategy_id=None,
                linked_resource_id=linked,
                research_only=True,
                human_review_required=True,
                book_id=book,
            )
        )
        days_whole = max(1, days)
        return CounterpartyLeg(
            oid,
            "otc_trade",
            hub,
            currency,
            start.date(),
            start.date() + timedelta(days=days_whole - 1),
            (1 if side == "BUY" else -1) * mwh / days_whole,
            price,
        )

    legs_by_counterparty["ALD"].append(
        trade(
            "demo-etrm-ald-1",
            "ETRM",
            "Aldermoor Energy plc",
            "SELL",
            "NBP",
            "GBP",
            33.10,
            600 * 60,
            front - timedelta(days=40),
            60,
            "demo-uk-nbp",
        )
    )
    trade(
        "demo-hedge-nbp-1",
        "DEMO_EXCHANGE",
        "demo.trader",
        "SELL",
        "NBP",
        "GBP",
        33.40,
        1_200 * 30,
        front,
        30,
        "demo-uk-nbp",
        linked="demo-haldor-24",  # the hedge of Haldor's front month (hedge-gap demo)
    )
    trade(
        "demo-hedge-ttf-1",
        "DEMO_EXCHANGE",
        "demo.nl.trader",
        "SELL",
        "TTF",
        "EUR",
        38.20,
        800 * 31,
        front,
        31,
        "demo-nl-ttf",
    )

    def mark(hub: str, month: str) -> float | None:
        return marks.get((hub, month))

    sizing: dict[str, dict] = {}
    for cpty, name, entity, rating, currency, target, collateral, why in COUNTERPARTIES:
        probe = CreditLine(
            counterparty_id=cpty,
            name=name,
            limit_amount=1.0,
            currency=currency,
            collateral_amount=collateral,
            receivable_days=50,
        )
        exposure = credit_exposure(
            probe,
            legs_by_counterparty[cpty],
            today=today,
            mark=mark,
            fx=lambda source, target_currency: 1.0 if source == target_currency else None,
        )
        net = exposure.net_exposure
        limit = max(50_000.0, round(net / target / 25_000) * 25_000)
        sizing[cpty] = {"name": name, "net": round(net), "limit": limit, "why": why}
        session.add(
            CreditLineRecord(
                counterparty_id=cpty,
                name=name,
                aliases=[name.upper()],
                legal_entity=entity,
                limit_amount=limit,
                currency=currency,
                collateral_amount=collateral,
                rating=rating,
                contract_ids=[
                    leg.reference
                    for leg in legs_by_counterparty[cpty]
                    if leg.kind == "supply_contract"
                ],
                receivable_days=50,
                valid_until=date(today.year + 1, 9, 30),
                updated_by="demo-seed",
                updated_at_utc=now,
            )
        )

    session.add(
        TraderMandateRecord(
            mandate_id="DEMO-UK-1",
            trader="demo.trader",
            display_name="NBP desk trader",
            book_ids=["demo-uk-nbp"],
            # The UK desk buys continental gas for delivery at NBP (the Kestrel UK leg buys at
            # TTF): TTF is inside its mandate, so the first look shows one breach (Rhinmark's
            # credit line) and one watch (Nordvik), not a hub breach (Operations review 25).
            hubs=["NBP", "TTF"],
            max_net_mwh_per_month=160_000,
            max_tenor_months=24,
            physical_allowed=True,
            financial_allowed=True,
            min_hedge_ratio_pct=0.0,
            max_hedge_ratio_pct=80.0,
            valid_until=date(today.year + 1, 9, 30),
            updated_by="demo-seed",
            updated_at_utc=now,
        )
    )
    session.add(
        TraderMandateRecord(
            mandate_id="DEMO-NL-1",
            trader="demo.nl.trader",
            display_name="TTF desk trader",
            book_ids=["demo-nl-ttf"],
            # The continental desk may place its TTF gas at the neighbouring hubs, so a
            # locational opportunity out of TTF passes the mandate's hub check, and may trade
            # at CEGH, where the desk holds storage (the whole-book plan trades only where a
            # mandate in force allows).
            hubs=["TTF", "THE", "ZTP", "PEG", "CEGH"],
            # Room for the Operations cargo (9.6 GWh sent out over four days, whichever month
            # they fall in) on top of the desk's largest month, so the size stays below watch.
            max_net_mwh_per_month=90_000,
            max_tenor_months=12,
            physical_allowed=True,
            financial_allowed=True,
            valid_until=date(today.year + 1, 9, 30),
            updated_by="demo-seed",
            updated_at_utc=now,
        )
    )

    for terminal, name, country, hub, regas, entry, fuel, port, sail in (
        ("demo-gate", "Rotterdam terminal", "NL", "TTF", 1.30, 0.45, 0.9, 120_000, 0.0),
        ("demo-zee", "Zeebrugge terminal", "BE", "ZTP", 1.10, 0.40, 1.0, 110_000, 0.5),
        ("demo-grain", "Thames terminal", "GB", "NBP", 1.05, 0.30, 0.7, 95_000, 1.5),
    ):
        session.add(
            LngTerminalTermsRecord(
                terminal_id=terminal,
                name=name,
                country=country,
                hub=hub,
                regas_tariff_per_mwh=regas,
                entry_tariff_per_mwh=entry,
                fuel_retention_pct=fuel,
                port_costs_per_cargo=port,
                other_per_mwh=0.0,
                extra_sailing_days=sail,
                source_note="Simulated figures, not published tariffs.",
                updated_by="demo-seed",
                updated_at_utc=now,
            )
        )
    # Risk's approved hedge band for Haldor: 60-80 %. The front month is half covered by the
    # linked NBP hedge and later months not at all, so the demo desk shows a hedge gap
    # (opportunity type G, must-act lane) computed from the book alone.
    session.add(
        HedgeApprovalRecord(
            contract_id="demo-haldor-24",
            min_hedge_ratio_pct=60.0,
            max_hedge_ratio_pct=80.0,
            approval_ref="Risk committee RC-07",
            valid_until=date(today.year + 1, 9, 30),
            notes="Approved by the risk committee.",
            updated_by="demo.risk",
            updated_at_utc=now,
        )
    )
    # Two fictional outages for the ticker and the map: a large unplanned one and a derate.
    session.add_all(_demo_outages(now))
    # A local-sale route for the TTF contract, so the scenario can allocate. The NBP contracts
    # land at terminals; a route from there needs TSO entry tariffs, which the demo does not
    # invent, so their volume stays unallocated and the scenario says so.
    session.add(
        RouteCandidateRecord(
            route_id="demo-route-ttf-local",
            route_name="Sell locally at TTF",
            start_point_name="TTF",
            target_point_name="TTF",
            business_model="VIRTUAL_HUB_SALE",
            route_legs=[],
            required_entry_point_name=None,
            required_exit_point_name=None,
            required_tso_access=[],
            source_systems=["demo_route_template"],
            active=True,
            created_at_utc=now,
        )
    )
    _seed_cross_border_position(session, now, today)
    # Contract kinds: deterministic, so no random stream moves.
    seed_typed_contracts(session, now, today)
    _seed_simulated_vessels(session, now)
    seed_market_around_the_book(session, now, rng, history_days=history_days)
    seed_demo_review_case(session, now)
    seed_demo_storage_and_assumptions(session, now)
    session.flush()
    seed_demo_gas_day(session, now)
    seed_demo_beach(session, now)
    seed_demo_market(session, now, history_days)
    if _load_demo_market().d1_planted(today):
        seed_lng_disruption_case(session, now)
    seed_demo_regas_case(session, now)
    return sizing


#: The demo's regas auction case: one cargo's slot at the Rotterdam terminal for the TTF book.
DEMO_REGAS_CASE_ID = "rac-demo-gate"


def seed_demo_regas_case(session, now: datetime) -> str:
    """One open regas auction case, live-priced (acceptance 2026-12-03, finding 6).

    No hub price is entered by hand: the answer reads the demo market (simulated, so it is an
    illustration, never a bid level), and the cargo is offered at a TTF formula, so the case
    stays coherent with the board on any day. Its dates move with ``now`` on every seed; the
    owner is the demo's own counterparty Rhinmark. Invented figures, labelled demo.
    """

    from eurogas_nexus.application.regas_auction import _apply, load_definition, normalise
    from eurogas_nexus.db.models import RegasAuctionCaseRecord

    first = _month_start(now.date(), 2) + timedelta(days=9)
    values = {
        "title": "Gate slot (demo case)",
        "terminal": {"terminal_id": "gate-terminal", "name": "Gate (Rotterdam)", "hub": "TTF"},
        "slot": {"first_day": first.isoformat(),
                 "last_day": (first + timedelta(days=3)).isoformat(),
                 "quantity": "1000", "unit": "GWh"},
        "auction": {"format": "rising_rounds",
                    "opens_at": (now - timedelta(days=1)).isoformat(),
                    "closes_at": (now + timedelta(days=2)).isoformat(),
                    "time_zone": "Europe/Amsterdam", "quotation": "per_mwh", "level": "0.40"},
        "owner": {"counterparty_id": "RHM", "name": "Rhinmark Handel GmbH"},
        "offer": {"kind": "formula", "index_hub": "TTF", "slope": "1", "constant": "-2.00",
                  "constant_unit": "MWh", "tolerance_pct": "5",
                  "expires_at": (now + timedelta(days=2, hours=2)).isoformat()},
        "costs": {"regas_fee": {"value": "450000"}, "losses": {"value": "1"},
                  "berthing": {"value": "120000"}, "entry": {"value": "0.50"}},
    }
    inputs = normalise(values, definition=load_definition(), previous=None, actor="demo-seed",
                       now=now)
    row = session.get(RegasAuctionCaseRecord, DEMO_REGAS_CASE_ID)
    if row is None:
        row = RegasAuctionCaseRecord(case_id=DEMO_REGAS_CASE_ID, book_id="demo-nl-ttf",
                                     state="open", version=1, created_by="demo-seed",
                                     created_at_utc=now, updated_by="demo-seed",
                                     updated_at_utc=now)
        session.add(row)
    row.state, row.updated_at_utc = "open", now
    _apply(row, inputs)
    session.flush()
    return row.case_id


def demo_agency_case_inputs(now: datetime, first: date, last: date) -> dict:
    """A won agency slot's case inputs, checked by the product's own ``normalise``.

    The owner (Rhinmark, the demo's counterparty) keeps the gas and its price; the desk books
    the slot under the agency fixed-fee contract template and buys no cargo. The auction
    closed three days before ``now``. Invented figures, labelled demo.
    """

    from eurogas_nexus.application.regas_auction import load_definition, normalise

    terminal_id, terminal = DEMO_OPS_TERMINAL
    values = {
        "title": f"Agency slot for {DEMO_AGENCY_OWNER} (demo case)",
        "terminal": {"terminal_id": terminal_id, "name": terminal, "hub": "TTF"},
        "slot": {"first_day": first.isoformat(), "last_day": last.isoformat(),
                 "quantity": f"{6_000 * ((last - first).days + 1)}", "unit": "MWh"},
        "auction": {"format": "rising_rounds",
                    "opens_at": (now - timedelta(days=5)).isoformat(),
                    "closes_at": (now - timedelta(days=3)).isoformat(),
                    "time_zone": "Europe/Amsterdam", "quotation": "per_mwh", "level": "0.35"},
        "owner": {"counterparty_id": "RHM", "name": DEMO_AGENCY_OWNER},
        "contract": {"template": "agency_fixed_fee"},
        "offer": {"kind": "none"},
        # The contract's own cost lines (the owner bears them), simulated figures.
        "costs": {"regas_fee": {"value": "450000"}, "gas_in_kind": {"value": "1"},
                  "port_dues": {"value": "120000"}, "entry": {"value": "0.50"}},
    }
    return normalise(values, definition=load_definition(), previous=None, actor="demo-seed",
                     now=now - timedelta(days=5))


def refresh_demo_regas_cases(session, now: datetime) -> dict[str, int]:
    """Keep the demo's regas cases openable as the days pass; a tester's case is kept.

    The open case (``rac-demo-gate``) whose auction has closed is moved to a window around
    ``now`` again while it is still the seed's own (version 1, last written by the seed). An
    agency case an older build stored as a placeholder (``inputs = {"demo": true}``, answered
    409 "case_inputs_incomplete") gets real inputs for its own slot days.
    """

    from eurogas_nexus.db.models import RegasAuctionCaseRecord, RegasSlotRecord

    counts = {"regas_cases_refreshed": 0, "regas_placeholders_fixed": 0}
    row = session.get(RegasAuctionCaseRecord, DEMO_REGAS_CASE_ID)
    if (row is not None and row.state == "open" and row.version == 1
            and row.updated_by == "demo-seed" and row.auction_closes_at_utc is not None
            and _aware(row.auction_closes_at_utc) < now):
        seed_demo_regas_case(session, now)
        counts["regas_cases_refreshed"] += 1
    for case in session.query(RegasAuctionCaseRecord).filter(
            RegasAuctionCaseRecord.case_id.like("demo-ops-agency-%")).all():
        if case.inputs != {"demo": True}:
            continue
        slot = session.query(RegasSlotRecord).filter(
            RegasSlotRecord.source_reference == case.case_id).first()
        if slot is None:
            continue
        closed = _aware(case.closed_at_utc or case.created_at_utc)
        first = _gas_day_of(slot.window_start_utc)
        last = _gas_day_of(slot.window_end_utc) - timedelta(days=1)
        case.inputs = demo_agency_case_inputs(closed + timedelta(days=3), first, last)
        counts["regas_placeholders_fixed"] += 1
    session.flush()
    return counts


#: LNG-3 planted case D1 (``demo_market.PLANTED_CASES``): the LNG book, its cargoes, slots
#: and the inputs the disruption optimiser reads. Every figure is illustrative and labelled;
#: none is a terminal's published tariff.
D1_BOOK = "demo-lng-nwe"
D1_SOURCE = "DEMO_Sim"
D1_TERMINALS = (
    # terminal id, name, country, hub, extra sailing days versus the reference voyage
    ("demo-gate", "Rotterdam terminal", "NL", "TTF", 0.0),
    ("demo-zee", "Zeebrugge terminal", "BE", "ZTP", 0.5),
    ("demo-dunk", "Dunkerque terminal", "FR", "PEG", 0.5),
    ("demo-huelva", "Huelva terminal", "ES", "PVB", -2.5),
    ("demo-montoir", "Montoir terminal", "FR", "PEG", 0.5),
)
D1_CARGOES = ("demo-lng-a", "demo-lng-b", "demo-lng-c")
D1_SLOTS = ("demo-d1-zee", "demo-d1-gate", "demo-d1-huelva", "demo-d1-dunk")
D1_OFFERS = (
    "demo-d1-borrow",
    "demo-d1-send",
    "demo-d1-store",
    "demo-d1-int",
    "demo-d1-hint",
    "demo-d1-spot",
)
#: LNG-4: another company's carrier due at the Dunkerque berth (the line-up, illustrative).
D1_CALLS = ("demo-d1-dk-call",)
D1_LABEL = "simulated: illustrative, not a published tariff"


def clear_lng_disruption_case(session) -> None:
    """Remove the D1 rows, so a re-seed on any other day leaves no disruption behind."""

    from eurogas_nexus.db.models import (
        LngBerthCallRecord,
        LngCapacityOfferRecord,
        LngDeliveryObligationRecord,
        LngDisruptionDecisionRecord,
        LngDisruptionRunRecord,
        LngSlotTermsRecord,
        LngVoyageTermsRecord,
        PipelineSupplyRecord,
        RegasSlotRecord,
    )

    for model, column, values in (
        (LngBerthCallRecord, LngBerthCallRecord.call_id, D1_CALLS),
        (LngCapacityOfferRecord, LngCapacityOfferRecord.offer_id, D1_OFFERS),
        (LngSlotTermsRecord, LngSlotTermsRecord.slot_id, D1_SLOTS),
        (RegasSlotRecord, RegasSlotRecord.slot_id, D1_SLOTS),
        (LngVoyageTermsRecord, LngVoyageTermsRecord.cargo_id, D1_CARGOES),
        (LngCargoRecord, LngCargoRecord.cargo_id, D1_CARGOES),
        (LngDeliveryObligationRecord, LngDeliveryObligationRecord.book_id, (D1_BOOK,)),
        (PipelineSupplyRecord, PipelineSupplyRecord.book_id, (D1_BOOK,)),
        (LngDisruptionRunRecord, LngDisruptionRunRecord.book_id, (D1_BOOK,)),
        (LngDisruptionDecisionRecord, LngDisruptionDecisionRecord.book_id, (D1_BOOK,)),
    ):
        session.query(model).filter(column.in_(values)).delete(synchronize_session=False)


def seed_lng_disruption_case(session, now: datetime) -> dict[str, int]:
    """D1: a late cargo in a small LNG book, with everything the re-optimisation reads.

    Relative to the gas day ``T`` six days ahead: Meridian holds the Zeebrugge slot from
    ``T`` (10 days, 100 GWh/d) and is due on ``T + 2`` (medium confidence); Halcyon is
    due at Rotterdam on ``T`` for a slot from ``T + 2``; Solace discharges at Huelva from
    ``T - 2`` (20 days at 50 GWh/d) against a firm 45,000 MWh/d delivery; a Dunkerque slot
    from ``T + 4`` is spare; a pipeline supply delivers 30,000 MWh/d at ZTP, and a spot flow
    68,000 more today and tomorrow, more than ZTP's stated prompt depth (40 GWh/d), so a plan
    books capacity to sell the rest at PEG and TTF.

    LNG-4: Meridian's demurrage is 76,000 USD/day under its voyage terms (converted at
    the reader's FX choice); Huelva offers interruptible capacity, so swapping Meridian
    with Solace can physically happen and is listed as breaking the Iberia delivery; the
    spare Dunkerque slot is worth 0.05 EUR/MWh released, a Dunkerque call holds the berth two
    gas days and another company's carrier (Rhinmark's, no quote held) is due there on ``T + 4``;
    Montoir offers a spot slot
    from ``T + 3``.
    """

    from eurogas_nexus.db.models import (
        LngBerthCallRecord,
        LngCapacityOfferRecord,
        LngDeliveryObligationRecord,
        LngSlotTermsRecord,
        LngVoyageTermsRecord,
        PipelineSupplyRecord,
        RegasSlotRecord,
    )
    from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date

    clear_lng_disruption_case(session)
    session.flush()
    today = now.date()
    t = today + timedelta(days=6)
    if session.get(TradingBookRecord, D1_BOOK) is None:
        session.add(TradingBookRecord(
            book_id=D1_BOOK, name="LNG NWE", legal_entity="NWG-NL", region="europe",
            business="LNG", base_currency="EUR", active=True, updated_by="demo-seed",
            updated_at_utc=now,
        ))
    for terminal_id, name, country, hub, sail in D1_TERMINALS:
        if session.get(LngTerminalTermsRecord, terminal_id) is None:
            session.add(LngTerminalTermsRecord(
                terminal_id=terminal_id, name=name, country=country, hub=hub,
                regas_tariff_per_mwh=0.0, entry_tariff_per_mwh=0.0, fuel_retention_pct=0.0,
                port_costs_per_cargo=0.0, other_per_mwh=0.0, extra_sailing_days=sail,
                source_note="Simulated figures, not published tariffs.", updated_by="demo-seed",
                updated_at_utc=now,
            ))

    def start(day: date) -> datetime:
        return gas_day_start_for_date(day)

    cargoes = (
        # id, vessel, terminal, ETA gas day, confidence, slot
        ("demo-lng-a", "Meridian", "Zeebrugge terminal", t + timedelta(days=2),
         "medium", "demo-d1-zee"),
        ("demo-lng-b", "Halcyon", "Rotterdam terminal", t, "high", "demo-d1-gate"),
        ("demo-lng-c", "Solace", "Huelva terminal", t - timedelta(days=2), "high",
         "demo-d1-huelva"),
    )
    # Where each cargo is at sea (lat, lon), the two fixes before it, and its terminal (lat, lon,
    # country), so the map can draw the vessel, its track and the way to go (simulated voyages).
    at_sea = {
        "demo-lng-a": ((40.6, -11.4), ((31.0, -25.0), (35.9, -18.0)), (51.33, 3.20, "BE")),
        "demo-lng-b": ((46.2, -9.6), ((34.0, -40.0), (40.5, -23.0)), (51.96, 4.04, "NL")),
        "demo-lng-c": ((34.5, -11.8), ((14.0, -19.5), (24.0, -17.0)), (37.10, -6.95, "ES")),
    }
    for cargo_id, vessel, terminal, eta, confidence, _slot in cargoes:
        departed = now - timedelta(days=8)
        here, (first, second), (dest_lat, dest_lon, dest_country) = at_sea[cargo_id]
        fixed = now - timedelta(hours=3)
        session.add(LngCargoRecord(
            cargo_id=cargo_id, vessel_name=vessel, status="laden", load_port="Load port",
            departed_at_utc=departed, destination_terminal=terminal,
            destination_country=dest_country, destination_lat=dest_lat, destination_lon=dest_lon,
            position_lat=here[0], position_lon=here[1], position_at_utc=fixed,
            track=[
                [first[1], first[0], (now - timedelta(days=3)).isoformat()],
                [second[1], second[0], (now - timedelta(days=1, hours=12)).isoformat()],
                [here[1], here[0], fixed.isoformat()],
            ],
            eta_utc=start(eta) + timedelta(hours=6), volume_m3=170_000.0, energy_gwh=1_000.0,
            book_id=D1_BOOK, source_system=D1_SOURCE, source_reference="demo:d1-cargo",
            updated_at_utc=now, eta_basis="master_notice", eta_confidence=confidence,
            eta_source=D1_SOURCE, eta_recorded_at_utc=now,
        ))
        usd = cargo_id == "demo-lng-a"
        session.add(LngVoyageTermsRecord(
            cargo_id=cargo_id, charter_reference=f"charter {vessel}", laytime_hours=36.0,
            demurrage_eur_per_day=None if usd else 70_000.0,
            demurrage_rate_per_day=76_000.0 if usd else None,
            demurrage_currency="USD" if usd else None,
            demurrage_terms="pro rata per hour after laytime (simulated)" if usd else None,
            boil_off_pct_per_day=0.10, diversion_allowed=True,
            diversion_note=None, source_reference=D1_LABEL, updated_at_utc=now,
        ))
    slots = (
        # id, terminal, first gas day, days, GWh/d, cargo
        ("demo-d1-zee", "Zeebrugge terminal", t, 10, 100.0, "demo-lng-a"),
        ("demo-d1-gate", "Rotterdam terminal", t + timedelta(days=2), 10, 100.0,
         "demo-lng-b"),
        ("demo-d1-huelva", "Huelva terminal", t - timedelta(days=2), 20, 50.0,
         "demo-lng-c"),
        ("demo-d1-dunk", "Dunkerque terminal", t + timedelta(days=4), 10, 100.0, None),
    )
    for slot_id, terminal, first, days, rate, cargo_id in slots:
        session.add(RegasSlotRecord(
            slot_id=slot_id, terminal_name=terminal, window_start_utc=start(first),
            window_end_utc=start(first + timedelta(days=days)), send_out_gwh_d=rate,
            energy_gwh=rate * days, cargo_id=cargo_id, book_id=D1_BOOK,
            source_system=D1_SOURCE, source_reference="demo:d1-slot", updated_at_utc=now,
        ))
    session.add(LngSlotTermsRecord(
        slot_id="demo-d1-zee", slot_days=10, storage_mwh=1_000_000.0,
        storage_profile="linear_decline", release_value_eur_mwh=0.10,
        source_reference=D1_LABEL, updated_at_utc=now,
    ))
    session.add(LngSlotTermsRecord(
        slot_id="demo-d1-dunk", slot_days=10, storage_mwh=1_000_000.0,
        storage_profile="linear_decline", release_value_eur_mwh=0.05, berth_days=2,
        source_reference=D1_LABEL, updated_at_utc=now,
    ))
    zee = "Zeebrugge terminal"
    for offer_id, terminal, kind, first, last, price, per_day, total, storage, hub in (
        ("demo-d1-borrow", zee, "borrow", t, t + timedelta(days=1), 0.10, 100_000.0, None, None,
         None),
        ("demo-d1-send", zee, "send_out", t, t + timedelta(days=15), 0.15, 50_000.0, None, None,
         None),
        ("demo-d1-store", zee, "storage", t, t + timedelta(days=15), 0.02, None, 300_000.0,
         None, None),
        ("demo-d1-int", zee, "interruptible", t, t + timedelta(days=25), 0.05, 100_000.0, None,
         0.01, None),
        ("demo-d1-hint", "Huelva terminal", "interruptible", t - timedelta(days=2),
         t + timedelta(days=25), 0.05, 50_000.0, None, 0.01, None),
        ("demo-d1-spot", "Montoir terminal", "slot", t + timedelta(days=3),
         t + timedelta(days=12), 0.15, 100_000.0, 1_000_000.0, None, "PEG"),
    ):
        session.add(LngCapacityOfferRecord(
            offer_id=offer_id, book_id=D1_BOOK, terminal_name=terminal, kind=kind,
            first_gas_day=first, last_gas_day=last, price_eur_mwh=price,
            max_mwh_per_day=per_day, max_mwh=total, storage_price_eur_mwh_day=storage,
            basis="indicative", counterparty="Terminal user", source_reference=D1_LABEL,
            valid_until_utc=None, updated_at_utc=now, hub=hub,
        ))
    session.add(LngBerthCallRecord(
        call_id="demo-d1-dk-call", terminal_name="Dunkerque terminal",
        label="Rhinmark carrier", counterparty="Rhinmark Handel GmbH",
        berth_gas_day=t + timedelta(days=4),
        berth_days=2, laytime_left_hours=24.0, demurrage_rate_per_day=65_000.0,
        demurrage_currency="EUR", boil_off_mwh_per_day=1_000.0,
        source_reference=D1_LABEL, updated_at_utc=now,
    ))
    session.add(LngDeliveryObligationRecord(
        obligation_id="demo-d1-iberia", book_id=D1_BOOK, counterparty="Iberia offtaker",
        contract_id=None, point="Huelva terminal", hub="PVB",
        first_gas_day=t - timedelta(days=2), last_gas_day=t + timedelta(days=17),
        mwh_per_day=45_000.0, firm=True, penalty_eur_mwh=None, source_reference=D1_LABEL,
        updated_at_utc=now,
    ))
    session.add(PipelineSupplyRecord(
        supply_id="demo-d1-pipe", book_id=D1_BOOK, label="North Sea pipeline (ZTP)",
        contract_id=None, hub="ZTP", point="ZTP", first_gas_day=today,
        last_gas_day=today + timedelta(days=60), mwh_per_day=30_000.0, cost_eur_mwh=None,
        curtailed=[], source_system=D1_SOURCE, source_reference=D1_LABEL, updated_at_utc=now,
        # LNG-4: the asset its gas flows through, so a REMIT message naming it curtails it.
        depends_on=[{"asset_name": "North Sea entry point", "kind": "entry point"}],
        outage_mode=None,
    ))
    # Extra Norwegian flow bought for today and tomorrow only, delivered at ZTP: with it ZTP
    # holds 98,000 MWh a gas day, more than its stated prompt depth and PEG's together
    # (demo_market.DEPTH_GWH_D, 40 GWh/d each), so the plan sells ZTP to its depth and books
    # capacity to PEG and then TTF for the rest (2026-12-14: the 30,000 above did that
    # against a 12,000 clip read as depth). Prompt days only, so the paper sold against the
    # late cargo at ZTP is still left over when the cargo is cancelled.
    session.add(PipelineSupplyRecord(
        supply_id="demo-d1-pipe-prompt", book_id=D1_BOOK,
        label="Norwegian spot flow (ZTP)", contract_id=None, hub="ZTP", point="ZTP",
        first_gas_day=today, last_gas_day=today + timedelta(days=1), mwh_per_day=68_000.0,
        cost_eur_mwh=None, curtailed=[], source_system=D1_SOURCE, source_reference=D1_LABEL,
        updated_at_utc=now, depends_on=[], outage_mode=None,
    ))
    session.flush()
    return {"cargoes": len(cargoes), "slots": len(slots), "offers": len(D1_OFFERS)}


#: The one decision case the demo opens for review (fixed id, so a re-seed replaces it).
DEMO_REVIEW_CASE_ID = "case-demo-review-haldor"


def seed_demo_review_case(session, now: datetime) -> int:
    """One case awaiting review, so the reviewer, risk and compliance desks have something
    to open: opened by the demo trader (a reviewer never reviews their own case), about the
    demo book's open Haldor volume. Replaced on a re-seed; never touches other cases.
    Returns rows written."""

    from eurogas_nexus.db.models.decision import DecisionCaseRecord
    from eurogas_nexus.db.repositories.audit import record_audit_event
    from eurogas_nexus.domain.ontology.vocabulary import DecisionCaseStatus

    existing = session.get(DecisionCaseRecord, DEMO_REVIEW_CASE_ID)
    if existing is not None:
        session.delete(existing)
        session.flush()
    gas_day = now.date().isoformat()
    session.add(
        DecisionCaseRecord(
            case_id=DEMO_REVIEW_CASE_ID,
            objective=(
                "The Haldor supply (Easington) volume is open on the NBP book; cover "
                "tomorrow on NBP day-ahead or from storage?"
            ),
            status=DecisionCaseStatus.UNDER_REVIEW.value,
            created_by="demo.trader",
            created_at_utc=now,
            updated_at_utc=now,
            gas_day=gas_day,
            delivery_product="DA",
            hub_id="NBP",
            portfolio_ref="demo-uk-nbp",
            snapshot_id="",
            decision_due_at_utc=now + timedelta(days=1),
            assumptions_json=[
                {"key": "haldor_dcq_mwh_d", "value": "24000", "source": "MANUAL",
                 "note": "Daily contract quantity of the Haldor contract"},
            ],
            alternatives_json=[
                {"alternative_id": "buy-nbp-da", "label": "Buy NBP day-ahead",
                 "description": "Priced at the simulated mark.", "economics_ref": "",
                 "warnings": ["simulated price"]},
                {"alternative_id": "draw-storage", "label": "Draw CEGH storage",
                 "description": "Within the book's storage terms.", "economics_ref": "",
                 "warnings": []},
            ],
            evidence_json=[],
            ai_findings_json=[],
            warnings_json=["Every figure behind it is simulated."],
        )
    )
    record_audit_event(
        session,
        event_type="decision.case",
        principal="demo-seed",
        action="decision_case_create",
        resource=f"decision_case:{DEMO_REVIEW_CASE_ID}",
        outcome="created",
        severity="info",
        detail=f"demo seed; gas_day={gas_day}; status=UNDER_REVIEW",
        source_system="decision",
        now_utc=now,
    )
    session.flush()
    return 1


#: One demo contract of each typed kind; the master is first so its confirmation can name it.
#: The demo's beach supply contract (domain/beach), on the UK book.
DEMO_BEACH_CONTRACT = "demo-beach-esker"
TYPED_DEMO_CONTRACTS = ("demo-mspa-atlantic", "demo-mspa-atlantic-cn07", "demo-tender-skarv",
                        DEMO_BEACH_CONTRACT)


def seed_typed_contracts(session, now: datetime, today: date) -> None:
    """An LNG master, an FOB cargo under it and an upstream tender (fictional, labelled demo).

    The base columns come from the kinds' own derivation (``domain/contracts/kinds.py``), the
    same one the governed write uses. No credit line is named, so the designed credit states of
    the demo's counterparties are unchanged.
    """

    from eurogas_nexus.domain.contracts import examples, kinds

    no_line = {"counterparty_id": None}
    master_terms = kinds.parse_terms("LNG_MSPA", {**examples.mspa_terms(today), **no_line})
    # FOB at the load port: a cargo bought to be placed (the desk's diversion choice), so it is
    # exposure to its HH formula and no hub position; the demo's mandates keep their designed
    # headroom (a DES cargo of ~1 TWh would breach the TTF desk's monthly limit).
    cargo_terms = kinds.parse_terms(
        "LNG_CARGO",
        {**examples.cargo_terms(today), "delivery_term": "FOB", "discharge_terminal": None,
         "terminal_hub": None},
    )
    # A two-person desk's tender: tens of thousands of therms a day (about 0.5 GWh/d).
    tender_terms = kinds.parse_terms(
        "UPSTREAM_TENDER", {**examples.tender_terms(today), **no_line, "dcq": 17_000.0,
                            "min_dcq": 13_600.0, "max_dcq": 20_400.0}
    )
    # A beach contract on the UK book: twenty thousand therms a day (about 0.6 GWh/d), its
    # entry capacity in two stages: the annual base, booked, and an overnight top-up booked
    # each day until 03:00 UK time on the gas day (so tomorrow's is open, closing tomorrow).
    beach_terms = kinds.parse_terms("BEACH_SUPPLY", {
        **examples.beach_terms(today), **no_line, "dcq": str(DEMO_BEACH_DCQ_TH),
        "capacity": {
            "capacity_unit": "kWh/d",
            "stages": [
                {"key": "annual", "label": "Annual base", "target_pct": "70",
                 "product": "annual", "booked_by": "desk",
                 "window": {"opens_days_before": 210, "opens_at": "09:00",
                            "closes_days_before": 180, "closes_at": "17:00"}},
                {"key": "overnight", "label": "Overnight top-up", "target_pct": "101",
                 "product": "daily", "booked_by": "desk",
                 "window": {"opens_days_before": 2, "opens_at": "08:00",
                            "closes_days_before": 0, "closes_at": "03:00"}},
            ],
            "overrun": {"multiplier": "3", "of": "highest_capacity_price"},
        },
    })
    demo = CONTRACT_NOTE
    rows = (
        ("demo-mspa-atlantic", "Atlantic LNG MSPA", "LNG_MSPA", master_terms, None,
         "demo-nl-ttf", f"Price review: none. Heel: seller retains. {demo}"),
        ("demo-mspa-atlantic-cn07", "Atlantic cargo CN-07", "LNG_CARGO", cargo_terms,
         "demo-mspa-atlantic", "demo-nl-ttf", demo),
        ("demo-tender-skarv", "Skarv West tender", "UPSTREAM_TENDER", tender_terms, None,
         "demo-uk-nbp", f"Shortfall: seller pays the difference to NBP day-ahead. {demo}"),
        (DEMO_BEACH_CONTRACT, "Esker beach", "BEACH_SUPPLY", beach_terms, None, "demo-uk-nbp",
         f"Take-or-pay and make-up: stored, not computed. {demo}"),
    )
    for cid, name, kind, terms, master, book, unmodelled in rows:
        base = kinds.derive_base_fields(kind, terms, master=master_terms if master else None)
        fields = base.pop("notes_fields")
        notes = {**{k: v for k, v in fields.items() if v is not None}, "demo": True}
        variable = base.pop("variable_cost_gbp_mwh", None)
        if variable is not None:
            notes["variable_cost_gbp_mwh"] = variable
        session.add(
            UpstreamResourceContractRecord(
                contract_id=cid,
                contract_name=name,
                **base,
                tolerance_risk_allowance_gbp_mwh=None,
                owned_entry_capacity_mwh_per_day=None,
                owned_exit_capacity_mwh_per_day=None,
                notes=json.dumps(notes, sort_keys=True),
                book_id=book,
                contract_kind=kind,
                contract_kind_reviewed=True,
                kind_terms=kinds.canonical_terms(terms),
                unmodelled_terms=unmodelled,
                master_contract_id=master,
                created_at_utc=now,
                updated_at_utc=now,
            )
        )
        session.flush()


#: The beach contract's daily contract quantity, in therms a day (about 0.59 GWh/d).
DEMO_BEACH_DCQ_TH = 20_000
#: The annual entry capacity booked for it, and the overnight top-up booked each day (kWh/d).
DEMO_BEACH_ANNUAL_KWH_D = 412_000
DEMO_BEACH_OVERNIGHT_KWH_D = 180_000
#: The benchmark series its terms name (``reference_data/desk/beach_contract_*.toml``).
DEMO_BEACH_SERIES = "nbp-da-assessment"


def _beach_nominated_th(day: date) -> int:
    """The seller's simulated nomination for ``day``: about 19,400 th/d, fixed by the day."""

    return 19_400 + random.Random(f"demo-beach-{day.isoformat()}").randint(-200, 200)


def seed_demo_beach(session, now: datetime) -> dict[str, int]:
    """The beach contract's daily records from the start of the month to tomorrow; idempotent.

    All simulated and marked so, written by fixed id only where absent (a tester's records are
    kept): the annual capacity (booked), the overnight top-up booked for each day to today
    (tomorrow's is open, its window closing tomorrow at 03:00 UK time), the seller's
    nominations and, to yesterday, the allocations, the instruction to the scheduling agent
    (confirmed to today, marked as sent for tomorrow; the product sends nothing) and
    simulated values of the benchmark series to today. The benchmark values are simulated,
    never a published assessment: the licensed series enters only by hand or from the
    customer's own file.
    """

    from decimal import Decimal

    from eurogas_nexus.db.models import (
        BeachBenchmarkValueRecord,
        BeachDailyQuantityRecord,
        CapacityBookingRecord,
        GasDayNominationEventRecord,
    )
    from eurogas_nexus.domain.beach.quantities import gas_day_hours, to_mwh
    from eurogas_nexus.domain.market.gas_day import gas_day_label
    from eurogas_nexus.domain.market.units import price_per_mwh_factor

    counts = {"beach_capacity": 0, "beach_quantities": 0, "beach_instructions": 0,
              "beach_benchmarks": 0}
    contract = session.get(UpstreamResourceContractRecord, DEMO_BEACH_CONTRACT)
    if contract is None:
        return counts
    today = date.fromisoformat(gas_day_label(now))
    tomorrow = today + timedelta(days=1)
    first = today.replace(day=1)
    days = [first + timedelta(days=n) for n in range((tomorrow - first).days + 1)]
    point, point_key = "Esker Point terminal", "GB-ESKER-POINT"
    recorded = now - timedelta(hours=2)

    def booking(booking_id: str, stage: str, product: str, start: date, end: date,
                kwh_d: int, price: str) -> None:
        if session.get(CapacityBookingRecord, booking_id) is not None:
            return
        session.add(CapacityBookingRecord(
            booking_id=booking_id, source_system="BEACH", external_id=booking_id[6:],
            book_id=contract.book_id, kind="entry", facility_kind="point",
            facility_id=point_key, facility_name=point, operator=None, direction="ENTRY",
            product=product, firmness="firm", acquired_via="auction", first_gas_day=start,
            last_gas_day=end, quantity=float(kwh_d), quantity_unit="kWh/d",
            quantity_basis="per_day", price=float(price), price_unit="p/kWh/d",
            currency="GBP", counterparty=None, source_reference="simulated",
            content_hash=booking_id, recorded_at_utc=recorded, updated_at_utc=recorded,
            released_at_utc=None, contract_id=DEMO_BEACH_CONTRACT, stage_key=stage,
            booked_by="UK trader", booked_at_utc=recorded, recorded_by="UK trader",
            simulated=True,
        ))
        counts["beach_capacity"] += 1

    year_start = date(today.year if today.month >= 10 else today.year - 1, 10, 1)
    booking(f"BEACH:demo-esker-{year_start:%Y}-annual", "annual", "ANNUAL", year_start,
            date(year_start.year + 1, 9, 30), DEMO_BEACH_ANNUAL_KWH_D, "0.0100")
    for day in days:
        if day <= today:
            booking(f"BEACH:demo-esker-{day:%Y%m%d}-overnight", "overnight", "DAILY", day, day,
                    DEMO_BEACH_OVERNIGHT_KWH_D, "0.0150")

    deliveries: dict[date, ContractDeliveryRecord] = {}

    def quantity(kind: str, day: date, therms: int) -> None:
        quantity_id = f"demo-esker-{day:%Y%m%d}-{kind[:3]}"
        if session.get(BeachDailyQuantityRecord, quantity_id) is not None:
            return
        mwh = to_mwh(Decimal(therms), "th/d", gas_day_hours(day))
        session.add(BeachDailyQuantityRecord(
            quantity_id=quantity_id, contract_id=DEMO_BEACH_CONTRACT, kind=kind,
            book_id=contract.book_id, gas_day=day, revision=1, quantity=Decimal(therms),
            quantity_unit="th/d", quantity_mwh=mwh.quantize(Decimal("0.000001")),
            received_at_utc=recorded, origin="import", recorded_by="Scheduling import",
            recorded_at_utc=recorded, source_reference="simulated", note=None, simulated=True,
        ))
        delivery = deliveries.get(day) or session.get(ContractDeliveryRecord,
                                                      (DEMO_BEACH_CONTRACT, day))
        if delivery is None:
            delivery = ContractDeliveryRecord(
                contract_id=DEMO_BEACH_CONTRACT, gas_day=day, source_system="beach-records",
                source_reference=f"beach_{kind}:{quantity_id}", point=point,
                updated_at_utc=recorded,
            )
            session.add(delivery)
        deliveries[day] = delivery
        if kind == "nomination":
            delivery.nominated_mwh = float(mwh)
        else:
            delivery.allocated_mwh = float(mwh)
        counts["beach_quantities"] += 1

    for day in days:
        nominated = _beach_nominated_th(day)
        quantity("nomination", day, nominated)
        if day < today:
            # Metered a little under the nomination, as an allocation usually is.
            quantity("allocation", day, nominated - 60)
        # Tomorrow's is marked as sent and not yet confirmed; each step a few minutes after the
        # last, so the newest record is the furthest step.
        statuses = ("to_send", "sent") if day == tomorrow else ("to_send", "sent", "confirmed")
        for step, status in enumerate(statuses):
            event_id = f"demo-beach-{day:%Y%m%d}-{status}"
            if session.get(GasDayNominationEventRecord, event_id) is not None:
                continue
            confirmed = None
            if status == "confirmed":
                confirmed = float(to_mwh(Decimal(nominated), "th/d", gas_day_hours(day)))
            at = recorded + timedelta(minutes=10 * step)
            # Sent in the morning before the gas day, before the 14:30 UK nomination deadline;
            # never later than it was recorded.
            sent_at = None
            if status == "sent":
                sent_at = min(at, datetime.combine(day - timedelta(days=1), clock_time(11, 40),
                                                   tzinfo=ZoneInfo("Europe/London")))
            session.add(GasDayNominationEventRecord(
                event_id=event_id, gas_day=day, line_ref=f"contract:{DEMO_BEACH_CONTRACT}",
                hub="NBP", book_id=contract.book_id, step="nomination", status=status,
                quantity_mwh=confirmed, agent="scheduling agent", origin="import",
                recorded_by="Scheduling import", recorded_at_utc=at, sent_at_utc=sent_at,
                note=f"[{nominated} th/d] simulated", source_system=SOURCE, direction="in",
                point=point,
            ))
            counts["beach_instructions"] += 1

    _, factor = price_per_mwh_factor("GBp/th")
    for day in days:
        if day > today:
            continue  # tomorrow's day-ahead benchmark is not assessed yet
        value_id = f"demo-{DEMO_BEACH_SERIES}-{day:%Y%m%d}"
        if session.get(BeachBenchmarkValueRecord, value_id) is not None:
            continue
        per_mwh = Decimal(str(_curve_price("NBP", day.replace(day=1))))
        wiggle = Decimal(random.Random(f"demo-beach-bm-{day.isoformat()}").randint(-40, 40))
        pence = (per_mwh / factor + wiggle / 100).quantize(Decimal("0.01"))
        session.add(BeachBenchmarkValueRecord(
            value_id=value_id, series=DEMO_BEACH_SERIES, period_kind="gas_day",
            period=day.isoformat(), revision=1, value=pence, unit="GBp/th", licence="licensed",
            origin="import", entered_by="Scheduling import", entered_at_utc=recorded,
            source_file=None, note="simulated", simulated=True,
        ))
        counts["beach_benchmarks"] += 1
    return counts


def _clear_demo_beach(session) -> None:
    """Remove the beach contract's daily records and the simulated benchmark values."""

    from eurogas_nexus.db.models import (
        BeachBenchmarkValueRecord,
        BeachDailyQuantityRecord,
        CapacityBookingRecord,
        GasDayNominationEventRecord,
    )

    session.query(BeachDailyQuantityRecord).filter(
        BeachDailyQuantityRecord.contract_id == DEMO_BEACH_CONTRACT
    ).delete(synchronize_session=False)
    session.query(CapacityBookingRecord).filter(
        CapacityBookingRecord.contract_id == DEMO_BEACH_CONTRACT
    ).delete(synchronize_session=False)
    session.query(GasDayNominationEventRecord).filter(
        GasDayNominationEventRecord.line_ref == f"contract:{DEMO_BEACH_CONTRACT}"
    ).delete(synchronize_session=False)
    session.query(ContractDeliveryRecord).filter(
        ContractDeliveryRecord.contract_id == DEMO_BEACH_CONTRACT
    ).delete(synchronize_session=False)
    session.query(BeachBenchmarkValueRecord).filter(
        BeachBenchmarkValueRecord.simulated.is_(True)
    ).delete(synchronize_session=False)


def _seed_cross_border_position(session, now: datetime, today: date) -> None:
    """A TTF contract whose only sale is NBP through BBL, its route, and simulated tariffs."""

    label = _gas_year_label("current", today)
    session.add(
        UpstreamResourceContractRecord(
            contract_id=CROSS_BORDER_CONTRACT,
            contract_name="Kestrel UK leg (TTF, sold at NBP)",
            resource_type="PIPELINE_IMPORT",
            delivery_point_name="TTF",
            gas_year=label,
            delivery_quantity_mwh_per_day=600.0,
            contract_price_gbp_mwh=34.10,
            contract_price_currency="EUR",
            settlement_frequency="monthly",
            upstream_payment_lag_days=20,
            screen_sale_cash_lag_days=1,
            delivery_tolerance_pct=5.0,
            nomination_tolerance_pct=2.0,
            tolerance_risk_allowance_gbp_mwh=None,
            annual_financing_rate_pct=5.0,
            owned_entry_capacity_mwh_per_day=660.0,
            owned_exit_capacity_mwh_per_day=660.0,
            allowed_exit_points=["NBP"],
            # Bought to be sold at NBP: no local sale at TTF, so the optimiser routes it.
            eligible_sale_modes=["TARGET_MARKET_SALE"],
            notes=demo_contract_notes(
                "Sold at NBP through BBL.", CROSS_BORDER_COUNTERPARTY
            ),
            # The UK book sells it at NBP; inside its mandate (the NL book is near its own).
            book_id="demo-uk-nbp",
            created_at_utc=now,
            updated_at_utc=now,
        )
    )
    # The route names its crossing (Bacton BBL); the legs come from the market-area graph.
    session.add(
        RouteCandidateRecord(
            route_id=CROSS_BORDER_ROUTE,
            route_name="TTF -> BBL -> NBP",
            start_point_name="TTF",
            target_point_name="NBP",
            business_model="CROSS_BORDER_TRANSFER",
            route_legs=[
                {
                    "leg_id": "demo-bbl-capacity",
                    "country": "GB",
                    "tso": "BBL company",
                    "point_name": "Bacton (BBL)",
                    "direction": "EXIT",
                    "point_key": "ITP-00207",
                    "available_capacity_mwh_per_day": 660.0,
                    "capacity_product": "ANNUAL",
                    "firmness": "FIRM",
                }
            ],
            required_entry_point_name=None,
            required_exit_point_name=None,
            required_tso_access=[],
            source_systems=["demo_route_template"],
            active=True,
            created_at_utc=now,
        )
    )
    for row in _simulated_tariffs.simulated_tariff_records(
        today=today, now=now, gas_year=label, source_ref=f"{SOURCE}:simulated-tariff"
    ):
        session.add(TsoTariffRecord(**row))


#: Firm storage the demo desk holds at CEGH (fictional facility; the T1 case is found on it).
DEMO_STORAGE_ID = "demo-storage-cegh"
#: The demo's organisation assumption set and its approved version (fixed ids, so a volume an
#: older build seeded is topped up once and a tester's later version is kept).
DEMO_ASSUMPTION_SET_ID = "aset-demo-desk"
DEMO_ASSUMPTION_VERSION_ID = "asv-demo-desk-v1"
#: The storage cost the time-spread cases are measured against: capacity, injection and
#: withdrawal, EUR/MWh, summing to demo_market.STORAGE_COST_EUR_MWH (3.80). Invented.
DEMO_STORAGE_COSTS = (
    ("storage.capacity_fee", "2.80", "Storage capacity fee"),
    ("storage.injection_fee", "0.50", "Injection fee"),
    ("storage.withdrawal_fee", "0.50", "Withdrawal fee"),
)


def seed_demo_storage_and_assumptions(session, now: datetime) -> dict[str, int]:
    """Firm storage at CEGH and the demo assumption set with the storage costs; idempotent.

    Only what is absent is added (by fixed id): a facility or set a tester changed is kept,
    and a later version of the set (edited by a tester) stays the one in force.
    """

    from decimal import Decimal

    from eurogas_nexus.db.models import (
        AssumptionSetRecord,
        AssumptionSetVersionRecord,
        AssumptionValueRecord,
        StorageFacilityMasterRecord,
    )
    from eurogas_nexus.domain.valuation.assumptions import AssumptionValue, values_digest

    counts = {"storage": 0, "assumption_set": 0}
    if session.get(StorageFacilityMasterRecord, DEMO_STORAGE_ID) is None:
        session.add(
            StorageFacilityMasterRecord(
                facility_id=DEMO_STORAGE_ID,
                name="CEGH storage",
                market_hub="CEGH",
                country="AT",
                minimum_inventory_mwh=0.0,
                maximum_inventory_mwh=100_000.0,
                maximum_injection_mwh=1_000.0,
                maximum_withdrawal_mwh=1_200.0,
                injection_efficiency=0.995,
                withdrawal_efficiency=0.995,
                # The column is named in GBP; the demo states its fees in GBP accordingly.
                injection_cost_gbp_mwh=0.40,
                withdrawal_cost_gbp_mwh=0.40,
                terminal_inventory_mwh=None,
                valid_from_utc=datetime(now.year - 1, 4, 1, tzinfo=UTC),
                valid_to_utc=None,
                source_system=SOURCE,
                source_reference="demo:storage (fictional firm capacity)",
                active=True,
                created_at_utc=now,
            )
        )
        counts["storage"] = 1
    if session.get(AssumptionSetRecord, DEMO_ASSUMPTION_SET_ID) is None:
        values = [
            AssumptionValue(key=key, value=Decimal(value), unit="EUR/MWh", currency="EUR",
                            note=note)
            for key, value, note in DEMO_STORAGE_COSTS
        ]
        session.add(
            AssumptionSetRecord(
                set_id=DEMO_ASSUMPTION_SET_ID,
                name="Desk assumptions",
                book_id=None,
                description="House storage costs for the desk (not a published tariff).",
                created_by="demo-seed",
                created_at_utc=now,
            )
        )
        session.flush()
        session.add(
            AssumptionSetVersionRecord(
                version_id=DEMO_ASSUMPTION_VERSION_ID,
                set_id=DEMO_ASSUMPTION_SET_ID,
                version=1,
                effective_from=date(now.year - 1, 10, 1),
                effective_to=None,
                review_state="approved",
                note="House values.",
                values_sha256=values_digest(values),
                created_by="demo-seed",
                created_at_utc=now,
                approved_by="demo.risk",
                approved_at_utc=now,
            )
        )
        session.flush()
        for item in values:
            session.add(
                AssumptionValueRecord(
                    version_id=DEMO_ASSUMPTION_VERSION_ID,
                    key=item.key,
                    value=item.value,
                    unit=item.unit,
                    currency=item.currency,
                    range_low=None,
                    range_high=None,
                    note=item.note,
                )
            )
        counts["assumption_set"] = 1
    counts["storage_stock"] = seed_demo_storage_stock(session, now)
    session.flush()
    return counts


#: The stock the demo desk holds in its CEGH storage at the start of the seeded gas day (MWh).
DEMO_STORAGE_STOCK_MWH = 62_000.0


def seed_demo_storage_stock(session, now: datetime) -> int:
    """The demo storage's stock level for today's gas day; idempotent (one per gas day).

    A level recorded by a tester for the gas day (any id) is kept: only a gas day with no
    level at all gets the simulated one.
    """

    from eurogas_nexus.db.models import StorageInventoryObservationRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_label, gas_day_start_for_date

    today = date.fromisoformat(gas_day_label(now))
    start = gas_day_start_for_date(today)
    held = (
        session.query(StorageInventoryObservationRecord)
        .filter(
            StorageInventoryObservationRecord.facility_id == DEMO_STORAGE_ID,
            StorageInventoryObservationRecord.period_start_utc >= start,
        )
        .first()
    )
    if held is not None:
        return 0
    session.add(
        StorageInventoryObservationRecord(
            observation_id=f"{DEMO_STORAGE_ID}-stock-{today:%Y%m%d}",
            facility_id=DEMO_STORAGE_ID,
            inventory_mwh=DEMO_STORAGE_STOCK_MWH,
            observed_at_utc=min(start, now),
            period_start_utc=start,
            source_system=SOURCE,
            source_reference="demo:storage stock (fictional)",
            research_only=False,
            human_review_required=False,
        )
    )
    return 1


#: The demo gas day (Today → My gas day): what the schedule holds each day at the demo hubs.
#: (suffix, book, hub, direction, kind, label, point, MWh). Fictional; marked simulated.
#: The volumes balance each book within its band on a freshly seeded gas day, with the two
#: demo outages in force (Haldor capped to 18/70 of 2,400 MWh/d; Kestrel to 31/40 over most
#: of the day): UK at NBP 617.1 + 1,000 + 400 in, 600 sold + 1,420 offtake out; NL at
#: TTF about 1,429 + 480 send-out in, 1,400 + 510 out (a two-person desk's scale). On the
#: planted S1 gas days (``demo_market.S1_OPEN_MWH``) the offtake and the injection leave
#: the book open instead.
#: The UK book's TTF line keeps what BBL does not export (the TTF desk's split, below).
DEMO_GAS_DAY_SCHEDULE = (
    ("uk-offtake", "demo-uk-nbp", "NBP", "out", "customer_offtake",
     "Teesside industrial offtake", "Teesside", 1_420.0),
    ("uk-bbl-import", "demo-uk-nbp", "NBP", "in", "import",
     "BBL import on held capacity", "Bacton (BBL)", 400.0),
    # The Esker beach gas (about 19,400 th/d nominated) is sold on at NBP, so the UK book
    # stays inside its band on an ordinary gas day.
    ("uk-beach-sale", "demo-uk-nbp", "NBP", "out", "sale",
     "Esker beach gas sold at NBP", None, 568.6),
    ("uk-bbl-export", "demo-uk-nbp", "TTF", "out", "export",
     "BBL export to NBP on held capacity", "Julianadorp (BBL)", 400.0),
    ("nl-offtake", "demo-nl-ttf", "TTF", "out", "customer_offtake",
     "Groningen city-gate offtake", "Groningen", 1_400.0),
    ("nl-storage", "demo-nl-ttf", "TTF", "out", "storage_injection",
     "NL storage", None, 510.0),
)


def demo_gas_day_mwh(suffix: str, day: date, mwh: float) -> float:
    """A schedule line's volume on ``day``: the open volume on a planted S1 gas day."""

    market = _load_demo_market()
    if market.s1_planted(day):
        return market.S1_OPEN_MWH.get(suffix, mwh)
    return mwh
#: The demo's delegated split: the TTF desk clears the part of the UK book's TTF delivery that
#: is not exported through BBL (inside its mandate: DEMO-NL-1 holds TTF).
DEMO_GAS_DAY_SPLIT_MWH = 200.0
#: Who nominates each demo contract's gas (fictional names; a beach supply through an agent).
DEMO_NOMINATION_AGENTS = {
    "demo-haldor-24": "North Sea nominations agent",
    "demo-brae-10": "North Sea nominations agent",
}
#: Cash-out premium (short) and discount (long) against day-ahead per demo book, invented.
DEMO_CASH_OUT = (
    ("aset-demo-uk-balancing", "demo-uk-nbp", "GBP", "1.50", "1.20"),
    ("aset-demo-nl-balancing", "demo-nl-ttf", "EUR", "1.80", "1.40"),
)


def seed_demo_gas_day(session, now: datetime) -> dict[str, int]:
    """Today's and tomorrow's demo gas day: schedule, nominations, a send-out, a split; idempotent.

    Written by fixed id per gas day, only where absent, so a tester's change is kept and a
    volume an older build seeded gets them on its next roll-forward. Every row is simulated
    and says so. Nothing here nominates: the nominated quantities are what a scheduling
    system would have recorded.
    """

    from decimal import Decimal

    from eurogas_nexus.db.models import (
        AssumptionSetRecord,
        AssumptionSetVersionRecord,
        AssumptionValueRecord,
        GasDayDelegationRecord,
        GasDayNominationEventRecord,
        GasDayScheduleLineRecord,
    )
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_label, gas_day_start_for_date
    from eurogas_nexus.domain.valuation.assumptions import AssumptionValue, values_digest

    counts = {"gas_day_lines": 0, "gas_day_nominations": 0, "gas_day_slots": 0,
              "gas_day_splits": 0, "cash_out_sets": 0}
    if session.get(TradingBookRecord, "demo-uk-nbp") is None:
        return counts
    today = date.fromisoformat(gas_day_label(now))
    tomorrow = today + timedelta(days=1)
    for day in (today, tomorrow):
        for suffix, book, hub, direction, kind, label, point, mwh in DEMO_GAS_DAY_SCHEDULE:
            line_id = f"demo-gd-{day:%Y%m%d}-{suffix}"
            if session.get(GasDayScheduleLineRecord, line_id) is not None:
                continue
            session.add(GasDayScheduleLineRecord(
                line_id=line_id, gas_day=day, hub=hub, book_id=book, direction=direction,
                kind=kind, label=label, point=point, counterparty=None, contract_id=None,
                quantity_mwh=demo_gas_day_mwh(suffix, day, mwh), source_system=SOURCE,
                source_reference="demo:gas-day-schedule",
                simulated=True, updated_at_utc=now,
            ))
            counts["gas_day_lines"] += 1
    # Today's nominations as the scheduling system recorded them (tomorrow's is not sent yet:
    # My gas day reads the contract quantity for it, and says so).
    rng = random.Random(f"demo-gas-day-{today.isoformat()}")
    for cid, _name, point, _hub, dcq, *_rest in (*CONTRACTS, (CROSS_BORDER_CONTRACT, None,
                                                              "TTF", "TTF", 600.0)):
        if session.get(UpstreamResourceContractRecord, cid) is None:
            continue
        if session.get(ContractDeliveryRecord, (cid, today)) is not None:
            continue
        # Haldor has been under-delivering (see the delivery history): its scheduler nominated
        # 12 % under what the desk expects today, the one deliberate mismatch the checklist
        # shows; every other line is nominated within its tolerance. "What the desk expects"
        # is the contract quantity less an outage at the source, as the gas day reads it
        # (review round 3, R2: nominating against the contract quantity made three lines
        # under an outage read +28 % to +242 %).
        factor = 0.88 if cid == "demo-haldor-24" else 1 + rng.uniform(-0.005, 0.005)
        contract = session.get(UpstreamResourceContractRecord, cid)
        expected = _demo_expected_mwh(
            str(getattr(contract, "contract_name", None) or cid), _hub, today, dcq, now)
        session.add(ContractDeliveryRecord(
            contract_id=cid, gas_day=today,
            nominated_mwh=round(expected * factor, 1), allocated_mwh=None,
            tso="Transmission operator", point=point, source_system="DEMO",
            source_reference="demo:deliveries", updated_at_utc=now,
        ))
        counts["gas_day_nominations"] += 1
    # The nominations agent the demo contracts name (fictional), where the record names none.
    for cid in (*(row[0] for row in CONTRACTS), CROSS_BORDER_CONTRACT):
        contract = session.get(UpstreamResourceContractRecord, cid)
        if contract is not None and getattr(contract, "nomination_agent", None) is None:
            contract.nomination_agent = DEMO_NOMINATION_AGENTS.get(cid, "Shipper desk")
            counts["gas_day_agents"] = counts.get("gas_day_agents", 0) + 1
    # Statuses as the scheduling import recorded them; tomorrow's Brae North is still to send.
    for day, ref, hub, book, step, status, suffix in (
        (today, "contract:demo-haldor-24", "NBP", "demo-uk-nbp", "nomination", "confirmed",
         "haldor"),
        (today, f"contract:{CROSS_BORDER_CONTRACT}", "TTF", "demo-uk-nbp", "nomination",
         "confirmed", "kestrel-uk"),
        (today, "contract:demo-kestrel-18", "TTF", "demo-nl-ttf", "nomination", "confirmed",
         "kestrel"),
        (today, f"schedule:demo-gd-{today:%Y%m%d}-uk-bbl-import", "NBP", "demo-uk-nbp",
         "nomination", "confirmed", "bbl-in"),
        (today, f"schedule:demo-gd-{today:%Y%m%d}-uk-bbl-export", "TTF", "demo-uk-nbp",
         "nomination", "confirmed", "bbl-out"),
        (today, f"schedule:demo-gd-{today:%Y%m%d}-nl-storage", "TTF", "demo-nl-ttf",
         "nomination", "sent", "storage"),
        (tomorrow, "contract:demo-haldor-24", "NBP", "demo-uk-nbp", "nomination", "sent",
         "haldor"),
        (tomorrow, f"contract:{CROSS_BORDER_CONTRACT}", "TTF", "demo-uk-nbp", "nomination",
         "sent", "kestrel-uk"),
        (tomorrow, "contract:demo-kestrel-18", "TTF", "demo-nl-ttf", "nomination", "sent",
         "kestrel"),
        (tomorrow, f"schedule:demo-gd-{tomorrow:%Y%m%d}-uk-bbl-import", "NBP", "demo-uk-nbp",
         "nomination", "sent", "bbl-in"),
        (tomorrow, f"schedule:demo-gd-{tomorrow:%Y%m%d}-uk-bbl-export", "TTF", "demo-uk-nbp",
         "nomination", "sent", "bbl-out"),
        (tomorrow, f"schedule:demo-gd-{tomorrow:%Y%m%d}-nl-storage", "TTF", "demo-nl-ttf",
         "nomination", "sent", "storage"),
        (today, f"schedule:demo-gd-{today:%Y%m%d}-uk-beach-sale", "NBP", "demo-uk-nbp",
         "nomination", "confirmed", "beach-sale"),
        (tomorrow, f"schedule:demo-gd-{tomorrow:%Y%m%d}-uk-beach-sale", "NBP", "demo-uk-nbp",
         "nomination", "sent", "beach-sale"),
    ):
        event_id = f"demo-nom-{day:%Y%m%d}-{suffix}"
        if session.get(GasDayNominationEventRecord, event_id) is not None:
            continue
        contract = (session.get(UpstreamResourceContractRecord, ref.split(":", 1)[1])
                    if ref.startswith("contract:") else None)
        session.add(GasDayNominationEventRecord(
            event_id=event_id, gas_day=day, line_ref=ref, hub=hub, book_id=book, step=step,
            status=status, quantity_mwh=None,
            agent=getattr(contract, "nomination_agent", None), origin="import",
            recorded_by=getattr(contract, "nomination_agent", None) or "Scheduling import",
            recorded_at_utc=now - timedelta(hours=2), note=None, source_system=SOURCE,
        ))
        counts["gas_day_statuses"] = counts.get("gas_day_statuses", 0) + 1
    counts["gas_day_trade_nominations"] = seed_demo_trade_nominations(session, now)
    # One LNG send-out day: tomorrow at the demo Rotterdam terminal, for the NL book.
    slot_id = f"demo-slot-gate-{tomorrow:%Y%m%d}"
    if session.get(RegasSlotRecord, slot_id) is None:
        session.add(RegasSlotRecord(
            slot_id=slot_id, terminal_name="Rotterdam terminal", terminal_country="NL",
            terminal_lat=None, terminal_lon=None,
            window_start_utc=gas_day_start_for_date(tomorrow),
            window_end_utc=gas_day_start_for_date(tomorrow + timedelta(days=1)),
            send_out_gwh_d=0.48, energy_gwh=0.48, cargo_id=None, book_id="demo-nl-ttf",
            source_system="DEMO_Sim", source_reference="demo:regas-slot", updated_at_utc=now,
        ))
        counts["gas_day_slots"] += 1
    split_id = f"demo-split-{today:%Y%m%d}"
    if (session.get(GasDayDelegationRecord, split_id) is None
            and session.get(UpstreamResourceContractRecord, CROSS_BORDER_CONTRACT) is not None):
        session.add(GasDayDelegationRecord(
            delegation_id=split_id, gas_day_from=today, gas_day_to=tomorrow, until_utc=None,
            book_id="demo-uk-nbp", hub="TTF", line_ref=f"contract:{CROSS_BORDER_CONTRACT}",
            mwh_per_day=DEMO_GAS_DAY_SPLIT_MWH, trader="demo.nl.trader", mandate_id="DEMO-NL-1",
            note="Split: the TTF desk clears what is not exported through BBL.",
            assigned_by="demo-seed", assigned_at_utc=now, revoked_by=None, revoked_at_utc=None,
            source_system=SOURCE,
        ))
        counts["gas_day_splits"] += 1
    for set_id, book, currency, short, long_ in DEMO_CASH_OUT:
        if session.get(AssumptionSetRecord, set_id) is not None:
            continue
        values = [
            AssumptionValue(key="balancing.short_premium", value=Decimal(short),
                            unit=f"{currency}/MWh", currency=currency,
                            note="Cash-out premium over day-ahead"),
            AssumptionValue(key="balancing.long_discount", value=Decimal(long_),
                            unit=f"{currency}/MWh", currency=currency,
                            note="Cash-out discount under day-ahead"),
        ]
        session.add(AssumptionSetRecord(
            set_id=set_id, name=f"{BOOK_LABELS.get(book, book)} balancing", book_id=book,
            description="House cash-out premium and discount for the book.",
            created_by="demo-seed", created_at_utc=now,
        ))
        session.flush()
        version_id = f"{set_id}-v1"
        session.add(AssumptionSetVersionRecord(
            version_id=version_id, set_id=set_id, version=1,
            effective_from=date(now.year - 1, 10, 1), effective_to=None,
            review_state="approved", note="House values.",
            values_sha256=values_digest(values), created_by="demo-seed", created_at_utc=now,
            approved_by="demo.risk", approved_at_utc=now,
        ))
        session.flush()
        for item in values:
            session.add(AssumptionValueRecord(
                version_id=version_id, key=item.key, value=item.value, unit=item.unit,
                currency=item.currency, range_low=None, range_high=None, note=item.note,
            ))
        counts["cash_out_sets"] += 1
    session.flush()
    counts.update(seed_demo_operations(session, now))
    return counts


#: Closed gas days kept with their schedule and nomination records (the completed group): a
#: fresh seed writes them, a roll after a pause fills the days it missed.
GAS_DAY_HISTORY_DAYS = 14


def backfill_demo_gas_days(session, now: datetime, days: int = GAS_DAY_HISTORY_DAYS) -> int:
    """Write each of the last ``days`` closed gas days the store lacks, as it was recorded.

    Each day is written by :func:`seed_demo_gas_day` at that day's own morning (09:00 UTC on
    the gas day), so its schedule lines and the scheduling import's statuses carry the times
    they would have been recorded at; a day already held is skipped (fixed ids, a tester's
    change kept). Returns the days written.
    """

    from eurogas_nexus.db.models import GasDayScheduleLineRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_label, gas_day_start_for_date

    if session.get(TradingBookRecord, "demo-uk-nbp") is None:
        return 0
    today = date.fromisoformat(gas_day_label(now))
    written = 0
    for back in range(days, 0, -1):
        day = today - timedelta(days=back)
        if session.get(GasDayScheduleLineRecord,
                       f"demo-gd-{day:%Y%m%d}-{DEMO_GAS_DAY_SCHEDULE[0][0]}") is not None:
            continue
        seed_demo_gas_day(session, gas_day_start_for_date(day) + timedelta(hours=4))
        written += 1
    session.flush()
    return written


def close_demo_gas_days(session, now: datetime, days: int = GAS_DAY_HISTORY_DAYS) -> int:
    """Record the TSO's confirmation of each closed demo gas day's step still open.

    A demo step the scheduling import left "to send" or "sent" on a gas day that has ended is
    confirmed an hour after that day's nomination deadline, as the import would have recorded
    it (``origin="import"``, simulated). A step whose newest status someone entered by hand is
    left as they recorded it. Idempotent by fixed id. Returns the confirmations written.
    """

    import hashlib

    from eurogas_nexus.db.models import GasDayNominationEventRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_label
    from eurogas_nexus.domain.market.hub_cutoffs import nomination_deadline

    today = date.fromisoformat(gas_day_label(now))
    newest: dict[tuple[date, str], GasDayNominationEventRecord] = {}
    for row in (session.query(GasDayNominationEventRecord)
                .filter(GasDayNominationEventRecord.gas_day < today,
                        GasDayNominationEventRecord.gas_day >= today - timedelta(days=days))
                .order_by(GasDayNominationEventRecord.recorded_at_utc,
                          GasDayNominationEventRecord.event_id)):
        newest[(row.gas_day, row.line_ref)] = row
    written = 0
    for (day, ref), row in sorted(newest.items()):
        if (row.status not in ("to_send", "sent") or row.origin != "import"
                or row.source_system != SOURCE or not row.event_id.startswith("demo-")):
            continue
        event_id = f"demo-close-{day:%Y%m%d}-{hashlib.sha1(ref.encode()).hexdigest()[:16]}"
        if session.get(GasDayNominationEventRecord, event_id) is not None:
            continue
        at = max(nomination_deadline(day) + timedelta(hours=1), _aware(row.recorded_at_utc))
        session.add(GasDayNominationEventRecord(
            event_id=event_id, gas_day=day, line_ref=ref, hub=row.hub, book_id=row.book_id,
            step=row.step, status="confirmed", quantity_mwh=row.quantity_mwh, agent=row.agent,
            origin="import", recorded_by="Transmission operator", recorded_at_utc=at,
            note="simulated: confirmed after the gas day's deadline", source_system=SOURCE,
            counterparty=row.counterparty, direction=row.direction, point=row.point,
            shipper_code=row.shipper_code,
            counterparty_shipper_code=row.counterparty_shipper_code,
            counterparty_quantity_mwh=row.counterparty_quantity_mwh,
        ))
        written += 1
    session.flush()
    return written


#: Operations (web client stage 2) on a first run: a cargo sending out over several gas days at
#: the Rotterdam terminal (the desk's cargo), an agency slot sending out an owner's cargo (the
#: owner keeps the gas), and the capacity they and the Easington beach contract run on. Every
#: figure is illustrative and labelled simulated; ids carry the gas day so a roll adds the
#: day's rows and never rewrites an old one.
DEMO_OPS_TERMINAL = ("demo-gate", "Rotterdam terminal")
DEMO_AGENCY_OWNER = "Rhinmark Handel GmbH"


def seed_demo_operations(session, now: datetime) -> dict[str, int]:
    import hashlib

    from eurogas_nexus.db.models import CapacityBookingRecord
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_nexus.db.models.regas_auction import RegasAuctionCaseRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_label, gas_day_start_for_date

    counts = {"ops_cargoes": 0, "ops_slots": 0, "ops_bookings": 0, "ops_agency_cases": 0}
    if session.get(TradingBookRecord, "demo-nl-ttf") is None:
        return counts
    today = date.fromisoformat(gas_day_label(now))
    tag = f"{today:%Y%m%d}"
    terminal_id, terminal = DEMO_OPS_TERMINAL
    cargo_id, slot_id = f"demo-ops-cargo-{tag}", f"demo-ops-slot-{tag}"
    start = gas_day_start_for_date(today)
    # One of each at a time: a roll adds the next only once the last has run out.
    cargo_running = session.query(RegasSlotRecord).filter(
        RegasSlotRecord.source_reference == "demo:operations-slot",
        RegasSlotRecord.window_end_utc > start).first() is not None
    agency_running = session.query(RegasSlotRecord).filter(
        RegasSlotRecord.slot_id.like("demo-ops-agency-slot-%"),
        RegasSlotRecord.window_end_utc > start).first() is not None
    capacity_running = session.query(CapacityBookingRecord).filter(
        CapacityBookingRecord.booking_id.like("DEMO:entry-easington-%"),
        CapacityBookingRecord.last_gas_day >= today + timedelta(days=3)).first() is not None
    if not cargo_running and session.get(LngCargoRecord, cargo_id) is None:
        session.add(LngCargoRecord(
            cargo_id=cargo_id, vessel_name="Northwind", status="discharging",
            load_port="Load port", departed_at_utc=now - timedelta(days=14),
            destination_terminal=terminal, destination_country="NL",
            eta_utc=gas_day_start_for_date(today) - timedelta(hours=4), volume_m3=1_550.0,
            energy_gwh=9.6, book_id="demo-nl-ttf", source_system="DEMO_Sim",
            source_reference="demo:operations-cargo", updated_at_utc=now,
        ))
        counts["ops_cargoes"] += 1
    if not cargo_running and session.get(RegasSlotRecord, slot_id) is None:
        session.add(RegasSlotRecord(
            slot_id=slot_id, terminal_name=terminal, terminal_country="NL",
            window_start_utc=gas_day_start_for_date(today),
            window_end_utc=gas_day_start_for_date(today + timedelta(days=4)),
            send_out_gwh_d=2.4, energy_gwh=9.6, cargo_id=cargo_id, book_id="demo-nl-ttf",
            source_system="DEMO_Sim", source_reference="demo:operations-slot",
            updated_at_utc=now,
        ))
        counts["ops_slots"] += 1
    # The cargo is sold ex-terminal as it sends out, booked in the ETRM as one sale over the
    # four send-out days, so the desk's TTF position and its gas day are both unchanged. (Kept
    # once as a gas-day schedule line only, the sale reached the gas day but not the position:
    # the desk read 2,400 MWh/d long today it had sold, review round 4.)
    sale_id = f"demo-ops-sale-{tag}"
    if not cargo_running and session.get(ScreenOrderObservationRecord, sale_id) is None:
        session.add(ScreenOrderObservationRecord(
            order_observation_id=sale_id, provider_id="ETRM", venue="ETRM",
            account_label="Ex-terminal buyer", external_order_id=sale_id, side="SELL",
            order_type="LIMIT", hub="TTF", product="BOM", contract_code="TTF-BOM",
            delivery_start_utc=start,
            delivery_end_utc=gas_day_start_for_date(today + timedelta(days=4)),
            price=round(_curve_price("TTF", _month_start(today, 0)), 2), currency="EUR",
            unit="EUR/MWh", quantity_mwh=2_400.0 * 4,
            filled_quantity_mwh=2_400.0 * 4, remaining_quantity_mwh=0, status="FILLED",
            observed_at_utc=now - timedelta(days=1), source_system="ETRM",
            source_reference="demo:operations-cargo-sale", linked_strategy_id=None,
            linked_resource_id=None, research_only=True, human_review_required=True,
            book_id="demo-nl-ttf",
        ))
    session.flush()
    counts["ops_sale_nominations"] = _nominate_demo_cargo_sale(session, now)
    # The agency slot: won at a regas auction under a contract where the desk does not buy the
    # cargo (``regas_auction.position_seam``: no cargo purchase), so the gas is the owner's.
    case_id = f"demo-ops-agency-{tag}"
    if not agency_running and session.get(RegasAuctionCaseRecord, case_id) is None:
        session.add(RegasAuctionCaseRecord(
            case_id=case_id, book_id="demo-nl-ttf", title=f"Agency slot for {DEMO_AGENCY_OWNER}",
            terminal_id=terminal_id, terminal_name=terminal, hub="TTF", counterparty_id="RHM",
            counterparty_name=DEMO_AGENCY_OWNER, state="won",
            auction_closes_at_utc=now - timedelta(days=3),
            inputs=demo_agency_case_inputs(now, today + timedelta(days=1),
                                           today + timedelta(days=3)),
            version=1, created_by="demo-seed", created_at_utc=now, updated_by="demo-seed",
            updated_at_utc=now, closed_by="demo-seed", closed_at_utc=now - timedelta(days=3),
            close_note="Won (simulated demo case).",
            position_seam={
                "booked": True, "hedges": [], "cargo_purchase": None,
                "hedges_note": "The owner keeps the gas and its price: the desk books no hedge "
                               "for it.",
                "regas_slot": {"terminal_name": terminal, "hub": "TTF", "book_id": "demo-nl-ttf",
                               "source_system": "REGAS_AUCTION", "source_reference": case_id},
            },
        ))
        counts["ops_agency_cases"] += 1
    agency_slot = f"demo-ops-agency-slot-{tag}"
    if not agency_running and session.get(RegasSlotRecord, agency_slot) is None:
        session.add(RegasSlotRecord(
            slot_id=agency_slot, terminal_name=terminal, terminal_country="NL",
            window_start_utc=gas_day_start_for_date(today + timedelta(days=1)),
            window_end_utc=gas_day_start_for_date(today + timedelta(days=4)),
            send_out_gwh_d=6.0, energy_gwh=18.0, cargo_id=None, book_id="demo-nl-ttf",
            source_system="REGAS_AUCTION", source_reference=case_id, updated_at_utc=now,
        ))
        counts["ops_slots"] += 1
    # Capacity: Easington entry for the Haldor beach contract (GB entry capacity is held in
    # kWh/d; 2,000 MWh/d covers the contract while the field is out, not once it is back) and
    # the Rotterdam send-out the cargo runs on.
    for booking_id, kind, facility_kind, facility_id, name, direction, book, quantity, unit in (
        (f"DEMO:entry-easington-{tag}", "entry", "point", "GB-EASINGTON", "Easington",
         "ENTRY", "demo-uk-nbp", 2_000_000.0, "kWh/d"),
        (f"DEMO:sendout-gate-{tag}", "send_out", "terminal", terminal_id, terminal, None,
         "demo-nl-ttf", 2_400.0, "MWh/d"),
    ):
        if capacity_running or session.get(CapacityBookingRecord, booking_id) is not None:
            continue
        session.add(CapacityBookingRecord(
            booking_id=booking_id, source_system="DEMO", external_id=booking_id.split(":")[1],
            book_id=book, kind=kind, facility_kind=facility_kind, facility_id=facility_id,
            facility_name=name, operator="Transmission operator", direction=direction,
            product="DAILY", firmness="firm", acquired_via="auction", first_gas_day=today,
            last_gas_day=today + timedelta(days=6), quantity=quantity, quantity_unit=unit,
            quantity_basis="per_day", price=None, price_unit=None, currency=None,
            counterparty=None, source_reference="demo:operations-capacity",
            content_hash=hashlib.sha256(booking_id.encode()).hexdigest(), recorded_at_utc=now,
            updated_at_utc=now, released_at_utc=None,
        ))
        counts["ops_bookings"] += 1
    session.flush()
    return counts


#: The demo's bilateral deal that delivers every gas day (sold to Aldermoor at NBP), and the
#: fictional shipper codes the demo scheduling system nominates it under (SCHED-1).
DEMO_TRADE_NOMINATED = "demo-etrm-ald-1"
DEMO_SHIPPER_CODES = {"own": "DEMO-EGN-01", "Aldermoor Energy plc": "DEMO-ALD-01"}


def _nominate_demo_cargo_sale(session, now: datetime) -> int:
    """Today's and tomorrow's nomination of the Northwind ex-terminal sale, matched in full, as
    the demo scheduling import would record it: a bilateral ETRM deal the scheduler never
    nominated is a reconciliation break, and this sale is not one of the demo's planted
    breaks. Idempotent by fixed id; nothing here nominates."""

    from eurogas_nexus.db.models import GasDayNominationEventRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_label, gas_day_start_for_date
    from eurogas_nexus.domain.market.hub_cutoffs import nomination_deadline

    today = date.fromisoformat(gas_day_label(now))
    added = 0
    sales = session.query(ScreenOrderObservationRecord).filter(
        ScreenOrderObservationRecord.source_reference == "demo:operations-cargo-sale").all()
    for order in sales:
        start, end = order.delivery_start_utc, order.delivery_end_utc
        if start.tzinfo is None:
            start, end = start.replace(tzinfo=UTC), end.replace(tzinfo=UTC)
        days = max(1, round((end - start).total_seconds() / 86_400))
        quantity = round(float(order.quantity_mwh) / days, 1)
        for day in (today, today + timedelta(days=1)):
            if not start <= gas_day_start_for_date(day) < end:
                continue
            deadline = nomination_deadline(day)
            rows = [("sent", min(deadline - timedelta(hours=1), now - timedelta(minutes=30)))]
            if deadline + timedelta(hours=1) <= now:
                rows.append(("confirmed", deadline + timedelta(hours=1)))
            for status, at in rows:
                event_id = f"demo-nom-{day:%Y%m%d}-{order.order_observation_id}-{status}"
                if session.get(GasDayNominationEventRecord, event_id) is not None:
                    continue
                session.add(GasDayNominationEventRecord(
                    event_id=event_id, gas_day=day,
                    line_ref=f"trade:{order.order_observation_id}", hub=order.hub,
                    book_id=order.book_id, step="nomination", status=status,
                    quantity_mwh=quantity, agent=None, origin="import",
                    recorded_by="Scheduling import" if status == "sent"
                    else "Transmission operator",
                    recorded_at_utc=at, note=None, source_system=SOURCE,
                    counterparty=order.account_label, direction="out", point=None,
                    shipper_code=DEMO_SHIPPER_CODES["own"], counterparty_shipper_code=None,
                    counterparty_quantity_mwh=quantity if status == "confirmed" else None,
                ))
                added += 1
    return added


def seed_demo_trade_nominations(session, now: datetime) -> int:
    """Today's and tomorrow's nomination of the Aldermoor sale, as the demo scheduling
    import would record it (SCHED-1); idempotent by fixed id.

    Each gas day is nominated in full an hour before its nomination deadline; once the
    deadline has passed the demo TSO's response follows an hour after it. On an R1 gas day
    (``demo_market.r1_planted``) Aldermoor nominated less and the TSO confirmed the lesser
    quantity; on every other gas day it matches in full, so the reconciliation is quiet.
    Nothing here nominates: these are the statuses a scheduling system would have recorded.
    """

    from eurogas_nexus.db.models import GasDayNominationEventRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_label, gas_day_start_for_date
    from eurogas_nexus.domain.market.hub_cutoffs import nomination_deadline

    order = session.get(ScreenOrderObservationRecord, DEMO_TRADE_NOMINATED)
    if order is None:
        return 0
    market = _load_demo_market()
    today = date.fromisoformat(gas_day_label(now))
    start = order.delivery_start_utc
    end = order.delivery_end_utc
    if start.tzinfo is None:
        start, end = start.replace(tzinfo=UTC), end.replace(tzinfo=UTC)
    added = 0
    for day in (today, today + timedelta(days=1)):
        day_start = gas_day_start_for_date(day)
        if not start <= day_start < end:
            continue
        deadline = nomination_deadline(day)
        sent_at = min(deadline - timedelta(hours=1), now - timedelta(minutes=30))
        quantity = market.R1_ALDERMOOR_MWH
        matched = market.R1_COUNTERPARTY_MWH if market.r1_planted(day) else quantity
        rows = [("sent", sent_at, quantity, None)]
        if deadline + timedelta(hours=1) <= now:
            rows.append(("confirmed", deadline + timedelta(hours=1), matched, matched))
        for status, at, mwh, other in rows:
            event_id = f"demo-nom-{day:%Y%m%d}-ald-{status}"
            if session.get(GasDayNominationEventRecord, event_id) is not None:
                continue
            session.add(GasDayNominationEventRecord(
                event_id=event_id, gas_day=day, line_ref=f"trade:{DEMO_TRADE_NOMINATED}",
                hub="NBP", book_id=order.book_id, step="nomination", status=status,
                quantity_mwh=mwh, agent=None, origin="import",
                recorded_by="Scheduling import" if status == "sent" else "Transmission operator",
                recorded_at_utc=at, note=None, source_system=SOURCE,
                counterparty=order.account_label, direction="out", point=None,
                shipper_code=DEMO_SHIPPER_CODES["own"],
                counterparty_shipper_code=DEMO_SHIPPER_CODES.get(order.account_label),
                counterparty_quantity_mwh=other,
            ))
            added += 1
    return added


def retire_simulated_tariffs(session) -> int:
    """Delete simulated demo tariffs a published or reviewed row now names (the rule of
    ``application/simulated_tariffs.retire_simulated_tariffs``); idempotent."""

    return _simulated_tariffs.retire_simulated_tariffs(session)


# ---------------------------------------------------------------------------
# The market around the book: reference network, flows, storage, LNG, power
# ---------------------------------------------------------------------------


#: The demo's EU countries other than those it lists (IT, AT, ES, HU and the rest) are a few
#: points fuller than the listed ones, as they usually are in winter; invented.
EU_REST_FILL_PREMIUM_PCT = 6.0
EU_REST_FILL_MAX_PCT = 95.0


def _aggregate_eu_storage(rows: list, profiles: dict) -> None:
    """Make each day's simulated EU total the sum of its parts (acceptance 2026-12-03: the
    EU total at 82.3 % sat above every country listed, implying the unlisted ones were 95 %
    full). EU stock = the listed countries' stock + the rest of EU's working capacity at the
    listed countries' fill plus a small premium; flows scale with the listed countries'.
    The EU rows keep their ids, capacity and every random draw (nothing else moves)."""

    listed = [code for code in profiles if code != "EU"]
    by_day: dict[str, dict[str, object]] = {}
    for row in rows:
        if getattr(row, "source_dataset", None) == "AGSI":
            by_day.setdefault(row.metadata_json["gasDayStart"], {})[row.country] = row
    for day_rows in by_day.values():
        eu = day_rows.get("EU")
        parts = [day_rows[code] for code in listed if code in day_rows]
        if eu is None or len(parts) != len(listed):
            continue
        capacity = sum(float(part.working_capacity_twh) for part in parts)
        stock = sum(float(part.inventory_twh) for part in parts)
        rest = float(eu.working_capacity_twh) - capacity
        listed_fill = 100 * stock / capacity
        rest_fill = min(EU_REST_FILL_MAX_PCT, listed_fill + EU_REST_FILL_PREMIUM_PCT)
        total = stock + rest * rest_fill / 100
        scale = float(eu.working_capacity_twh) / capacity
        eu.inventory_twh = round(total, 4)
        eu.fill_pct = round(100 * total / float(eu.working_capacity_twh), 2)
        eu.injection_twh_d = round(sum(float(p.injection_twh_d) for p in parts) * scale, 5)
        eu.withdrawal_twh_d = round(sum(float(p.withdrawal_twh_d) for p in parts) * scale, 5)


def _shape(by_month: list[float | None], day: date) -> float:
    """A monthly-mean shape read on one day: linear between mid-months, wrapping the year."""

    values = [v or 0.0 for v in by_month]
    position = (day.month - 1) + (day.day - 15) / 30.0
    lower = math.floor(position)
    weight = position - lower
    return values[lower % 12] * (1 - weight) + values[(lower + 1) % 12] * weight


class _Wobble:
    """Multiplicative AR(1) noise: day-to-day persistence, as a real series has."""

    def __init__(self, rng: random.Random, sigma: float, persistence: float = 0.8) -> None:
        self.rng, self.sigma, self.persistence, self.state = rng, sigma, persistence, 0.0

    def __call__(self) -> float:
        self.state = self.persistence * self.state + self.rng.gauss(0, self.sigma)
        return max(0.0, 1.0 + self.state)


def _closed_gas_days(now: datetime, count: int) -> list[tuple[date, datetime, datetime]]:
    """The ``count`` newest closed gas days, oldest first: (day, start UTC, end UTC)."""

    open_start = gas_day_start_utc(now)
    open_day = (open_start + timedelta(hours=7)).date()
    days = []
    for back in range(count, 0, -1):
        day = open_day - timedelta(days=back)
        noon = datetime.combine(day, datetime.min.time(), tzinfo=UTC).replace(hour=12)
        start = gas_day_start_utc(noon)
        end = gas_day_start_utc(start + timedelta(hours=30))
        days.append((day, start, end))
    return days


def _received(end: datetime, now: datetime) -> datetime:
    """A closed day's figure arrives a few hours after the day ends, never after ``now``."""

    return min(end + timedelta(hours=3), now)


def _flow_row(point_id, name, operator, direction, gwh, day, start, end, now):
    kwh = round(gwh * 1_000_000, 1)
    return FlowObservationRecord(
        observation_id=f"demo-flow-{point_id}-{operator}-{direction}-{day:%Y%m%d}"[:64],
        point_id=point_id,
        point_name=name,
        direction=direction,
        kind="actual",
        flow_mcm_d=None,
        original_value=kwh,
        original_unit="kWh/d",
        period_start_utc=start,
        period_end_utc=end,
        observed_at_utc=_received(end, now),
        source_system=SOURCE,
        source_reference="demo:flows",
        source_record_id=f"{point_id}-{operator}-{direction}-{day.isoformat()}",
        freshness="daily",
        research_only=True,
        metadata_json={
            "pointKey": point_id,
            "operatorKey": operator,
            "directionKey": direction,
            "unit": "kWh/d",
            "simulated": True,
        },
        normalizer_version="entsog-native-units-v1",
        native_rate_json={
            "unit_text": "kWh/d",
            "normalized_unit": "kWh/day",
            "quantity_kind": "energy",
            "rate_basis": "day",
            "energy_kwh_per_day": str(kwh),
            "volume_mcm_per_day": None,
            "normalizer_version": "entsog-native-units-v1",
        },
    )


def seed_market_around_the_book(
    session,
    now: datetime,
    rng: random.Random,
    *,
    history_days: int = HISTORY_DAYS,
    storage_history_days: int | None = None,
    map_days: int = MAP_FLOW_DAYS,
    power_days: int = POWER_DAYS,
    load_reference: bool = True,
    skip_existing: bool = False,
) -> dict[str, int]:
    """Reference network plus simulated physical history; returns row counts by table.

    The windows end at ``now``. ``skip_existing`` (the roll-forward) writes only rows whose
    key is not stored yet, so a stored day is never rewritten.
    """

    profiles = json.loads(PROFILES.read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    if load_reference:
        reference = seed_reference_bundle(session, now=now)
        counts["reference_points"] = (reference.get("nodes") or {}).get("upserted", 0)
    days = _closed_gas_days(now, history_days) if history_days > 0 else []
    rows: list = []

    # The long series (storage, LNG, pipeline landings) reach back seven gas years, so the
    # fundamentals reads draw their five-year ranges from simulated history on the demo desk.
    if storage_history_days is None:
        storage_history_days = (
            STORAGE_HISTORY_DAYS if history_days == HISTORY_DAYS else history_days
        )
    storage_days = (
        _closed_gas_days(now, storage_history_days) if storage_history_days > 0 else []
    )
    recent = {day for day, _, _ in days}

    # Pipeline landings: every registry point every day, so the coverage rule sees full days.
    # The days shared with the other series draw from the shared generator exactly as before;
    # older years from their own, with a slow level drift that eases in beyond that window.
    for point in LANDING_POINTS:
        shape = profiles["landing_points"][point.point_id]["gwh_d_by_month"]
        wobble = _Wobble(rng, 0.025)
        older = _Wobble(random.Random(f"demo-landing-history-{point.point_id}"), 0.025)
        phase = sum(ord(letter) for letter in point.point_id)
        newest = storage_days[-1][0] if storage_days else None
        for day, start, end in storage_days:
            is_recent = day in recent
            age = (newest - day).days if newest else 0
            ramp = 0.0 if is_recent else min(1.0, max(0.0, (age - len(recent)) / 60))
            drift = 1 + ramp * (
                0.08 * math.sin(2 * math.pi * day.toordinal() / (3.1 * 365) + phase)
                + 0.04 * math.sin(2 * math.pi * day.toordinal() / (1.7 * 365) + phase / 3)
            )
            gwh = _shape(shape, day) * (wobble() if is_recent else older()) * drift
            rows.append(
                _flow_row(point.point_id, point.label, point.operator, "entry", gwh, day, start,
                          end, now)
            )
    counts["landing_flows"] = len(rows)

    # Map points: a week of flows at located points (landing points already have theirs).
    landing_ids = {point.point_id for point in LANDING_POINTS}
    before = len(rows)
    for item in profiles["map_flows"]:
        if item["point_id"] in landing_ids:
            continue
        wobble = _Wobble(rng, 0.04)
        for day, start, end in days[-map_days:] if map_days > 0 else []:
            rows.append(
                _flow_row(item["point_id"], item["name"], item["operator"], item["direction"],
                          item["gwh_d"] * wobble(), day, start, end, now)
            )
    counts["map_flows"] = len(rows) - before

    # Storage (AGSI-shaped, per country and the EU total) and GB storage (National Gas-shaped).
    # Storage reaches back further than the other series (``STORAGE_HISTORY_DAYS``), and each
    # country's level drifts slowly from year to year, so the five-year range has a width.
    before = len(rows)
    for code, profile in profiles["storage"].items():
        capacity = profile["working_capacity_twh"]
        # The days of the other series draw from the shared generator exactly as before, so
        # nothing else on the demo desk changes; the older years have their own generator.
        fill_noise, flow_noise = _Wobble(rng, 0.004, 0.97), _Wobble(rng, 0.06)
        phase = sum(ord(letter) for letter in code)
        older = random.Random(f"demo-storage-history-{code}")
        old_fill, old_flow = _Wobble(older, 0.004, 0.97), _Wobble(older, 0.06)
        newest = storage_days[-1][0] if storage_days else None
        for day, start, end in storage_days:
            is_recent = day in recent
            fill_draw, flow_draw = (fill_noise, flow_noise) if is_recent else (old_fill, old_flow)
            # Older years drift a few points from year to year (the range gets a width); the
            # drift eases in over 60 days beyond the shared window and is 1 inside it.
            age = (newest - day).days if newest else 0
            ramp = 0.0 if is_recent else min(1.0, max(0.0, (age - len(recent)) / 60))
            drift = 1 + ramp * (
                0.07 * math.sin(2 * math.pi * day.toordinal() / (3.3 * 365) + phase)
                + 0.04 * math.sin(2 * math.pi * day.toordinal() / (1.9 * 365) + phase / 3)
            )
            fill = min(100.0, max(1.0, _shape(profile["fill_pct_by_month"], day) * fill_draw()
                                  * drift))
            rows.append(
                StorageObservationRecord(
                    observation_id=f"demo-agsi-{code}-{day:%Y%m%d}",
                    source_dataset="AGSI",
                    facility_id=code,
                    facility_name=f"{STORAGE_NAMES[code]}",
                    country=code,
                    inventory_twh=round(capacity * fill / 100, 4),
                    working_capacity_twh=capacity,
                    fill_pct=round(fill, 2),
                    injection_twh_d=round(
                        _shape(profile["injection_twh_d_by_month"], day) * flow_draw(), 5
                    ),
                    withdrawal_twh_d=round(
                        _shape(profile["withdrawal_twh_d_by_month"], day) * flow_draw(), 5
                    ),
                    period_start_utc=start,
                    period_end_utc=end,
                    observed_at_utc=_received(end, now),
                    source_system=SOURCE,
                    source_reference="demo:storage",
                    source_record_id=f"{code}-{day.isoformat()}",
                    freshness="daily",
                    research_only=True,
                    metadata_json={"code": code, "gasDayStart": day.isoformat(), "simulated": True},
                )
            )
    _aggregate_eu_storage(rows[before:], profiles["storage"])
    gb = profiles["gb"]
    gb_noise = _Wobble(rng, 0.08)
    for day, start, end in days:
        rows.append(
            StorageObservationRecord(
                observation_id=f"demo-ng-storage-GB-{day:%Y%m%d}",
                source_dataset="NG-SUPPLY",
                facility_id="GB-NTS-STORAGE",
                facility_name="Great Britain storage",
                country="GB",
                inventory_twh=None,
                working_capacity_twh=None,
                fill_pct=None,
                injection_twh_d=round(
                        _shape(gb["storage_injection_twh_d_by_month"], day) * gb_noise(), 5
                    ),
                withdrawal_twh_d=round(
                        _shape(gb["storage_withdrawal_twh_d_by_month"], day) * gb_noise(), 5
                    ),
                period_start_utc=start,
                period_end_utc=end,
                observed_at_utc=_received(end, now),
                source_system=SOURCE,
                source_reference="demo:storage",
                source_record_id=f"GB-{day.isoformat()}",
                freshness="daily",
                research_only=True,
                metadata_json={"gas_day": day.isoformat(), "simulated": True},
            )
        )
    counts["storage"] = len(rows) - before

    # LNG send-out (ALSI-shaped per country and the EU total; GB National Gas-shaped).
    before = len(rows)
    lng_series = [
        (code, f"{STORAGE_NAMES[code]} LNG", "ALSI", profile)
        for code, profile in profiles["lng"].items()
    ]
    lng_series.append(("GB", "Great Britain LNG", "NG-SUPPLY", None))
    # ALSI-shaped series reach back as far as storage (the LNG read's five-year range); the
    # days shared with the other series draw from the shared generator exactly as before, older
    # years from their own, with a slow level drift that eases in beyond the shared window.
    for code, name, dataset, profile in lng_series:
        noise = _Wobble(rng, 0.07)
        older = _Wobble(random.Random(f"demo-lng-history-{code}"), 0.07)
        phase = sum(ord(letter) for letter in code)
        series_days = days if profile is None else storage_days
        newest = series_days[-1][0] if series_days else None
        for day, start, end in series_days:
            is_recent = day in recent
            draw = noise if is_recent else older
            age = (newest - day).days if newest else 0
            ramp = 0.0 if is_recent else min(1.0, max(0.0, (age - len(recent)) / 60))
            drift = 1 + ramp * (
                0.12 * math.sin(2 * math.pi * day.toordinal() / (2.7 * 365) + phase)
                + 0.06 * math.sin(2 * math.pi * day.toordinal() / (1.6 * 365) + phase / 3)
            )
            if profile is None:
                send_out = _shape(gb["lng_send_out_twh_d_by_month"], day) * draw()
                stock = dtmi = None
            else:
                send_out = _shape(profile["send_out_twh_d_by_month"], day) * draw() * drift
                stock = round(_shape(profile["inventory_twh_by_month"], day) * draw(), 4)
                dtmi = _shape(profile["dtmi_twh_by_month"], day)
            terminal = "GB-NTS-LNG" if profile is None else code
            rows.append(
                LngObservationRecord(
                    observation_id=f"demo-lng-{terminal}-{day:%Y%m%d}",
                    source_dataset=dataset,
                    terminal_id=terminal,
                    terminal_name=name,
                    country=code,
                    inventory_twh=stock,
                    send_out_twh_d=round(send_out, 5),
                    dtmi_twh=None if dtmi is None else round(dtmi, 4),
                    period_start_utc=start,
                    period_end_utc=end,
                    observed_at_utc=_received(end, now),
                    source_system=SOURCE,
                    source_reference="demo:lng",
                    source_record_id=f"{terminal}-{day.isoformat()}",
                    freshness="daily",
                    research_only=True,
                    metadata_json={"code": code, "gasDayStart": day.isoformat(), "simulated": True},
                )
            )
    counts["lng"] = len(rows) - before

    # Power-system fundamentals by hour: load and generation only. No power price is written:
    # a simulated power price could be read as a market price (AGENTS.md rule 17).
    before = len(rows)
    # Whole UTC days up to last midnight: a half-filled today would read as a drop in burn.
    first_hour = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=power_days)
    for zone, metrics in profiles["power_hourly_mw"].items():
        for metric, by_hour in metrics.items():
            daily = _Wobble(rng, 0.08 if "wind" in metric else 0.03, 0.6)
            level = 1.0
            for hour in range(max(0, power_days) * 24):
                start = first_hour + timedelta(hours=hour)
                if start.hour == 0 or hour == 0:
                    level = daily()
                value = by_hour[start.hour] * level * (1 + rng.gauss(0, 0.01))
                rows.append(
                    PowerObservationRecord(
                        observation_id=f"demo-pw-{zone}-{metric}-{start:%Y%m%d%H}",
                        zone=zone,
                        metric=metric,
                        process_type="A16",
                        period_start_utc=start,
                        period_end_utc=start + timedelta(hours=1),
                        value=round(max(0.0, value), 1),
                        unit="MW",
                        source_system=SOURCE,
                        source_reference="demo:power",
                        published_at_utc=start + timedelta(hours=1),
                        ingested_at_utc=now,
                    )
                )
    counts["power"] = len(rows) - before
    if skip_existing:
        rows = _new_rows_only(session, rows)
        counts["written"] = len(rows)
    session.add_all(rows)
    session.flush()
    return counts


def _new_rows_only(session, rows: list) -> list:
    """Drop the rows whose primary key is already stored (one query per table and chunk)."""

    from sqlalchemy import inspect as sa_inspect

    by_model: dict[type, list] = {}
    for row in rows:
        by_model.setdefault(type(row), []).append(row)
    kept: list = []
    for model, items in by_model.items():
        key = sa_inspect(model).primary_key[0]
        existing: set = set()
        ids = [getattr(item, key.key) for item in items]
        for offset in range(0, len(ids), 500):
            chunk = ids[offset : offset + 500]
            existing.update(value for (value,) in session.query(key).filter(key.in_(chunk)))
        kept.extend(item for item in items if getattr(item, key.key) not in existing)
    return _without_stored_fixings(session, kept)


def _without_stored_fixings(session, rows: list) -> list:
    """Drop demo benchmark fixings for a (benchmark, day) any source has already stored.

    ``interest_rate_observations`` is unique on (benchmark_id, value_date) whatever the source,
    so a real BoE SONIA fixing stored by the catch-up made the demo's own row for that day
    fail the whole roll-forward on PostgreSQL, and the demo did not start (2026-11-18).
    """

    fixings = [row for row in rows if isinstance(row, InterestRateObservationRecord)]
    if not fixings:
        return rows
    days = {row.value_date for row in fixings}
    stored = {
        (benchmark, day)
        for benchmark, day in session.query(
            InterestRateObservationRecord.benchmark_id, InterestRateObservationRecord.value_date
        ).filter(InterestRateObservationRecord.value_date.in_(days))
    }
    # A benchmark a real source publishes is retired from the demo series by
    # ``retire_simulated_series``: writing its demo days again only to remove them churns
    # every start, so they are not written.
    real = {
        benchmark
        for (benchmark,) in session.query(InterestRateObservationRecord.benchmark_id)
        .filter(InterestRateObservationRecord.source_system != SOURCE)
        .distinct()
    }
    return [
        row for row in rows
        if not isinstance(row, InterestRateObservationRecord)
        or (
            (row.benchmark_id, row.value_date) not in stored
            and row.benchmark_id not in real
        )
    ]


# ---------------------------------------------------------------------------
# Real public data replaces the simulated fundamentals it covers
# ---------------------------------------------------------------------------

#: The simulated physical series, and the column that scopes each against the real rows of
#: the same table: once a real provider has stored a series for a scope (a country's storage,
#: a zone's power, a currency pair), the simulated one of that scope is removed, so no reader
#: mixes the two in one series or sums them twice. ``None``: the whole table is one scope
#: (ENTSOG flows: the simulated landing and map flows stand in for the whole network, and the
#: balance sums landing points across sources).
SIMULATED_SERIES = (
    ("flows", FlowObservationRecord, SOURCE, None),
    ("storage", StorageObservationRecord, SOURCE, "country"),
    ("lng", LngObservationRecord, SOURCE, "country"),
    ("power", PowerObservationRecord, SOURCE, "zone"),
    ("fx", FxObservationRecord, SOURCE, "pair"),
    ("rates", InterestRateObservationRecord, SOURCE, "benchmark_id"),
    # The two fictional outages feed the balance forecast; next to real UMMs they would be
    # counted as if they were market events.
    ("outages", RemitUmmRecord, "DEMO", None),
    # Simulated market vessels step aside once any real cargo row (a vessel feed) arrives.
    ("vessels", LngCargoRecord, SIMULATED_VESSEL_SOURCE, None),
)

#: Series whose demo rows are dated, and retire only from the first day a real row covers.
#: Real FX and benchmark rates rarely reach as far back as the simulated price history (the
#: ECB publishes a 90-day file; a demo started today holds one day). Deleting every older
#: demo rate left the year of simulated prices with nothing to convert at, so NBP-TTF,
#: EUR conversions and the reports refused ("no EURGBP rate held"). Each day still has one
#: source: simulated before real coverage starts, real from then on.
DATED_SIMULATED_SERIES = {"fx": "value_date", "rates": "value_date"}


def _scope(value) -> str:
    return str(value or "").strip().upper()


def _retire_dated(session, model, demo_source, column, demo_scopes, date_name) -> int:
    """Delete demo rows of each scope dated on or after that scope's first real row."""

    from sqlalchemy import func

    day = getattr(model, date_name)
    count = 0
    for scope in demo_scopes:
        first_real = (
            session.query(func.min(day))
            .filter(model.source_system != demo_source, func.upper(column) == _scope(scope))
            .scalar()
        )
        if first_real is None:
            continue
        count += (
            session.query(model)
            .filter(model.source_system == demo_source, column == scope, day >= first_real)
            .delete(synchronize_session=False)
        )
    return count


def retire_simulated_series(session) -> dict[str, int]:
    """Remove the simulated fundamentals that real provider rows now cover; idempotent.

    Only demo rows are deleted (``DEMO_Sim``, the demo outages); real rows are never read
    for anything but their scope. Demo prices, the demo book, its deliveries and its curve
    stay simulated and labelled so: no public source replaces them. Returns rows removed by
    series (a series with nothing to remove is left out).
    """

    removed: dict[str, int] = {}
    for name, model, demo_source, column_name in SIMULATED_SERIES:
        real = session.query(model).filter(model.source_system != demo_source)
        if column_name is None:
            if real.first() is None:
                continue
            count = session.query(model).filter(model.source_system == demo_source).delete(
                synchronize_session=False
            )
        else:
            column = getattr(model, column_name)
            covered = {_scope(value) for (value,) in real.with_entities(column).distinct()}
            if not covered:
                continue
            demo_scopes = [
                value
                for (value,) in session.query(column)
                .filter(model.source_system == demo_source)
                .distinct()
                if _scope(value) in covered
            ]
            count = 0
            dated = DATED_SIMULATED_SERIES.get(name)
            if demo_scopes and dated is None:
                count = (
                    session.query(model)
                    .filter(model.source_system == demo_source, column.in_(demo_scopes))
                    .delete(synchronize_session=False)
                )
            elif demo_scopes:
                count = _retire_dated(session, model, demo_source, column, demo_scopes, dated)
        if count:
            removed[name] = count
    tariffs = retire_simulated_tariffs(session)
    if tariffs:
        removed["tariffs"] = tariffs
    duplicated = _retire_duplicated_closes(session)
    if duplicated:
        removed["prices"] = duplicated
    session.flush()
    return removed


def _retire_duplicated_closes(session) -> int:
    """Delete the simulated close a real row states again: same hub, same product (tenor),
    same day. Nothing else of the hub goes: its other products, days and live quotes stay,
    simulated and labelled so (the demo exchange feed quotes them). Idempotent."""

    from sqlalchemy import and_, func, or_

    # Only the demo's own window: its newest stored close back one history length (the real
    # public history reaches back years; none of that has a simulated twin).
    newest = session.query(func.max(MarketObservationRecord.observed_at_utc)).filter(
        MarketObservationRecord.source_system == SOURCE,
        MarketObservationRecord.source_reference.in_(("demo:history", "demo:market"))).scalar()
    if newest is None:
        return 0
    first_day = _aware(newest).date() - timedelta(days=HISTORY_DAYS + 1)
    by_series: dict[tuple[str, str], list[date]] = {}
    for hub, tenor, day in sorted(_real_close_days(session, first_day)):
        by_series.setdefault((hub, tenor), []).append(day)
    count = 0
    stated_hub = MarketObservationRecord.metadata_json["hub"].as_string()
    stated_tenor = MarketObservationRecord.metadata_json["tenor"].as_string()
    for (hub, tenor), days in by_series.items():
        for offset in range(0, len(days), 100):  # one statement per hundred days
            spans = [
                and_(MarketObservationRecord.observed_at_utc
                     >= datetime.combine(day, datetime.min.time(), tzinfo=UTC),
                     MarketObservationRecord.observed_at_utc
                     < datetime.combine(day + timedelta(days=1), datetime.min.time(),
                                        tzinfo=UTC))
                for day in days[offset:offset + 100]
            ]
            count += (
                session.query(MarketObservationRecord)
                .filter(MarketObservationRecord.source_system == SOURCE,
                        MarketObservationRecord.source_reference.in_(
                            ("demo:history", "demo:market")),
                        stated_hub == hub, stated_tenor == tenor, or_(*spans))
                .delete(synchronize_session=False)
            )
    return count


# ---------------------------------------------------------------------------
# Roll-forward: keep the demo desk current after the server was paused
# ---------------------------------------------------------------------------


def _gas_day_of(start: datetime) -> date:
    """The gas day a stored period start belongs to (05:00/04:00 UTC start)."""

    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    return (start + timedelta(hours=7)).date()


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def roll_forward(session, now: datetime) -> dict[str, int]:
    """Extend the simulated demo series so they end at ``now`` again; idempotent.

    After the server was paused for days or weeks the demo history ends in the past, the
    curve ages out of the quote lookback and Today looks stale. This appends what is missing
    and nothing else:

    * physical series (flows, storage, LNG, power): the missing gas days and hours, keyed by
      date, so a stored day is never rewritten (``skip_existing``);
    * month-ahead history: the missing days, continuing the random walk from the last price;
    * the forward curve: a new end-of-day snapshot when the newest is older than a day (the
      newest snapshot wins, as with a real settlement), anchored to each hub's newest
      month-ahead close (``_anchored_curve``: its front month is that close);
    * demo FX: a new daily fixing row when the newest is older than a day;
    * deliveries of the demo contracts that still exist: the missing gas days, and the
      allocation of a day that was still pending;
    * the two fictional outages: published again from ``now`` once both have ended.

    Contracts, trades, credit lines, mandates, books and terminal terms - what testers edit -
    are not touched, and nothing outside the demo sources is read or written. A store that
    was never seeded is left alone (``{"seeded": 0}``).
    """

    from sqlalchemy import func

    counts: dict[str, int] = {}
    today = now.date()
    if session.get(TradingBookRecord, "demo-uk-nbp") is None:
        return {"seeded": 0}
    counts.update(ensure_demo_fixtures(session, now))
    # The newest simulated gas day of the daily series that are still simulated (real data
    # may have replaced some, see retire_simulated_series); none left: nothing to extend.
    last_flow = max(
        (
            _aware(value)
            for value in (
                session.query(func.max(model.period_start_utc))
                .filter(model.source_system == SOURCE)
                .scalar()
                for model in (FlowObservationRecord, StorageObservationRecord,
                              LngObservationRecord)
            )
            if value is not None
        ),
        default=None,
    )
    rng = random.Random(today.toordinal())
    newest_closed = _closed_gas_days(now, 1)[0][0]
    gap = 0 if last_flow is None else (newest_closed - _gas_day_of(last_flow)).days
    last_power = (
        session.query(func.max(PowerObservationRecord.period_start_utc))
        .filter(PowerObservationRecord.source_system == SOURCE)
        .scalar()
    )
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    power_gap = (
        0  # replaced by real power everywhere (or never seeded): nothing to extend
        if last_power is None
        else max(0, (midnight - (_aware(last_power) + timedelta(hours=1))).days + 1)
    )
    if gap > 0 or power_gap > 0:
        written = seed_market_around_the_book(
            session,
            now,
            rng,
            history_days=min(max(gap, 0), HISTORY_DAYS),
            storage_history_days=min(max(gap, 0), STORAGE_HISTORY_DAYS),
            map_days=min(max(gap, 0), MAP_FLOW_DAYS),
            power_days=min(power_gap, POWER_DAYS),
            load_reference=False,
            skip_existing=True,
        )
        counts["physical_rows"] = written.get("written", 0)

    counts["month_ahead_rows"] = _roll_month_ahead(session, now, rng)
    session.flush()
    # After the month-ahead: the curve is anchored to each hub's newest close.
    counts["curve_rows"] = _roll_curve(session, now)
    session.flush()
    counts.update(seed_demo_market(session, now, _demo_market_gap(session, now)))
    counts["fx_rows"] = _roll_fx(session, now)
    counts["henry_hub_rows"] = _roll_henry_hub(session, now)
    rate_rows = _new_rows_only(session, _demo_rate_rows(now, 14))
    session.add_all(rate_rows)
    counts["rate_rows"] = len(rate_rows)
    counts["delivery_rows"] = _roll_deliveries(session, now, rng)
    counts["outage_rows"] = _roll_outages(session, now)
    counts["vessel_rows"] = _roll_vessels(session, now)
    session.flush()
    # The book ages with the clock: completed, in progress and upcoming (demo_book.py).
    counts.update(roll_demo_book(session, now))
    session.flush()
    # What a real source covers stays real: the rows just appended for such a scope go again.
    for name, rows in retire_simulated_series(session).items():
        counts[f"replaced_by_real_{name}"] = rows
    return counts


def _newest(session, column, *filters):
    from sqlalchemy import func

    value = session.query(func.max(column)).filter(*filters).scalar()
    return None if value is None else _aware(value)


def _roll_curve(session, now: datetime) -> int:
    newest = _newest(
        session,
        MarketObservationRecord.observed_at_utc,
        MarketObservationRecord.source_system == SOURCE,
        MarketObservationRecord.source_reference == "demo:curve",
    )
    if newest is not None and now - newest < timedelta(hours=20):
        return 0
    today = now.date()
    last_closes = {}
    # The stored closes carry the level (``_level_fold``): the curve is anchored to them as
    # they are, so a roll or a restart never moves it.
    for hub, _currency in DEMO_PRICE_HUBS:
        last = _last_history(session, hub)
        if last is not None:
            price = float(last.price)
            last_closes[hub] = (price, _aware(last.observed_at_utc).date())
    currencies = dict(DEMO_PRICE_HUBS)
    rows = [
        _curve_row(hub, currencies[hub], first, price, now,
                   f"demo-{hub}-{first:%Y-%m}-c{today:%Y%m%d}")
        for hub, months in _anchored_curve(last_closes, today).items()
        for first, price in months.items()
    ]
    rows = _new_rows_only(session, rows)
    session.add_all(rows)
    return len(rows)


def _carried_month_ahead(hub: str, month_ahead: float, stored_day: date, day: date) -> float:
    """The month-ahead close of ``stored_day`` carried to ``day``: the close itself, or across
    a month turn the new front month moved by the same drift over the seasonal shape."""

    if stored_day >= day or _month_start(stored_day, 1) == _month_start(day, 1):
        return month_ahead
    drift = month_ahead - _curve_price(hub, _month_start(stored_day, 1))
    return _curve_price(hub, _month_start(day, 1)) + drift


def _anchored_curve(last_closes: dict[str, tuple[float, date]],
                    today: date) -> dict[str, dict[date, float]]:
    """Each hub's monthly curve on ``today`` for the risk horizon, anchored to its newest
    month-ahead close (``hub -> (close, day of the close)``).

    The front month (the month-ahead) is the close; every other month is priced as the demo
    market prices it (``DemoMarket.month_price``: the seasonal shape moved by the close's
    drift, held in the arbitrage band across hubs) plus the curve's month-on-month drift
    from the front month (``CURVE_DRIFT_PER_MONTH``, QA-T-02), so the curve and the marks
    agree with the close. A hub without a close (a provider prices it) gets no curve. Invented,
    simulated.
    """

    market = _demo_market(_load_demo_market())
    front = _month_start(today, 1)
    anchors = {hub: _carried_month_ahead(hub, close, day, today)
               for hub, (close, day) in last_closes.items()}
    market.set_anchors(today, anchors)
    return {
        hub: {
            first: round(month_ahead if first == front
                         else market.month_price(hub, today, month_ahead, first)
                         + _CURVE_SHAPE[hub][0] * CURVE_DRIFT_PER_MONTH * (offset - 1), 3)
            for offset, first in ((k, _month_start(today, k)) for k in range(HORIZON_MONTHS))
        }
        for hub, month_ahead in anchors.items()
    }


def _curve_row(hub: str, currency: str, first: date, price: float, now: datetime,
               observation_id: str) -> MarketObservationRecord:
    return MarketObservationRecord(
        observation_id=observation_id,
        market_venue="Demo",
        product=f"{hub} {first:%b-%y}",
        price=price,
        unit=f"{currency}/MWh",
        currency=currency,
        period_start_utc=datetime(first.year, first.month, 1, tzinfo=UTC),
        period_end_utc=datetime.combine(_month_start(first, 1), datetime.min.time(), tzinfo=UTC),
        observed_at_utc=now - timedelta(hours=1),
        source_system=SOURCE,
        source_reference="demo:curve",
        freshness="end_of_day",
        quality_score=0.0,
        research_only=True,
        metadata_json={"hub": hub, "tenor": f"{first:%Y-%m}", "simulated": True,
                       **_native(hub, price)},
    )


def _last_history(session, hub: str):
    return (
        session.query(MarketObservationRecord)
        .filter(MarketObservationRecord.source_system == SOURCE)
        .filter(MarketObservationRecord.source_reference == "demo:history")
        .filter(MarketObservationRecord.product == f"{hub} month-ahead")
        .order_by(MarketObservationRecord.observed_at_utc.desc())
        .first()
    )


def _ttf_drift_on(session, day: date) -> float:
    """TTF's stored month-ahead drift on ``day`` (0 when none), for a hub that follows it."""

    row = session.get(MarketObservationRecord, f"demo-TTF-ma-{day:%Y%m%d}")
    if row is None:
        return 0.0
    return float(row.price) - _curve_price("TTF", _month_start(day, 1))


#: The tenors a real daily price can state for a hub, and that the demo's own closes also carry.
_REAL_PRICE_TENORS = ("month-ahead", "day-ahead", "within-day")
#: One scale factor moves the whole simulated complex to the real market level; a hub whose
#: real price implies a factor outside this range (a garbage or non-price row) is ignored.
LEVEL_FACTOR_RANGE = (0.25, 4.0)
#: Live demo, 2026-12-14: every restart stepped the simulated prices (TTF month-ahead 73.70 to
#: 71.58) because each roll multiplied the board by ``real / newest stored close`` again. The
#: level is now applied once: a fresh seed writes its history at the real level, and from then
#: on the stored closes carry it and are read as they are (board, curve and closes alike). A
#: real price within this share of the stored level changes nothing (the simulated complex
#: moves on its own walk); a larger gap (a real index that first appears, or the walk drifted
#: away) is folded into the new daily closes by at most :data:`LEVEL_FOLD_STEP` a gas day
#: (a doubling in about :data:`LEVEL_FOLD_DAYS`), never in one step.
LEVEL_DEADBAND = 0.05
LEVEL_FOLD_STEP = 0.15
LEVEL_FOLD_DAYS = 5


def _real_price_rows(session, since: date | None = None, until: datetime | None = None):
    """Real (not demo, not ``*_Sim``) price observations as ``(hub, tenor, observed, price,
    currency)``, optionally from ``since`` on and up to ``until`` (a rehearsal's ``now`` never
    reads a price observed after it). The hub and tenor are the row's own statement
    (metadata), else the first word of its product."""

    stated_hub = MarketObservationRecord.metadata_json["hub"].as_string()
    stated_tenor = MarketObservationRecord.metadata_json["tenor"].as_string()
    query = (
        session.query(stated_hub, stated_tenor, MarketObservationRecord.product,
                      MarketObservationRecord.observed_at_utc, MarketObservationRecord.price,
                      MarketObservationRecord.currency, MarketObservationRecord.unit)
        .filter(MarketObservationRecord.source_system != SOURCE)
        .filter(~MarketObservationRecord.source_system.like("%\\_Sim", escape="\\"))
    )
    if since is not None:
        query = query.filter(MarketObservationRecord.observed_at_utc
                             >= datetime.combine(since, datetime.min.time(), tzinfo=UTC))
    if until is not None:
        query = query.filter(MarketObservationRecord.observed_at_utc <= _aware(until))
    rows = []
    for hub, tenor, product, observed, price, currency, unit in query:
        words = str(product or "").split(" ")
        hub = str(hub or words[0]).upper()
        if hub not in _CURVE_SHAPE or observed is None:
            continue
        rows.append((hub, str(tenor or " ".join(words[1:])).lower(), _aware(observed),
                     price, currency, unit))
    return rows


def _close_tenor(tenor: str) -> str:
    """A real row's tenor as the demo's closes name it: ``we ...`` is ``weekend``, ``bom ...``
    is ``bom`` (dated settlement labels), the rest unchanged."""

    words = tenor.split()
    first = words[0] if words else ""
    if first in ("we", "weekend"):
        return "weekend"
    return "bom" if first == "bom" else tenor


def _real_close_days(session, since: date | None = None) -> set[tuple[str, str, date]]:
    """``(hub, tenor, UTC day)`` a real row already states: the one simulated close each such
    row replaces. A real row for one product and day removes nothing else of that hub."""

    held = {*_REAL_PRICE_TENORS, "weekend", "bom"}
    out = set()
    for hub, tenor, observed, *_rest in _real_price_rows(session, since):
        tenor = _close_tenor(tenor)
        if tenor in held:
            out.add((hub, tenor, observed.date()))
    return out


def _real_level_factor(session, now: datetime,
                       reference: dict[str, float] | None = None) -> float:
    """The one factor that puts the simulated complex at the real price level; 1.0 without one.

    Each hub holding a real month-ahead, day-ahead or within-day price in the last
    ``BOARD_ANCHOR_LOOKBACK_DAYS`` days (never an imbalance price, a non-positive one, or one
    not per MWh in the hub's currency) gives ``real / its newest stored simulated month-ahead
    close``; a ratio outside :data:`LEVEL_FACTOR_RANGE` is ignored; the factor is the median of
    the rest. A fresh seed writes its whole history at this factor; afterwards only the gap
    beyond :data:`LEVEL_DEADBAND` is folded into new daily closes (``_level_fold``), one factor
    for every hub, so simulated spreads between hubs keep their designed proportions. The board
    and the curve read the stored closes as they are, so a roll or a restart never moves the
    level. Everything stays simulated.

    ``reference`` (hub -> price) stands in for the stored closes on a fresh seed, which has
    none yet. When one hub holds several real products at the same time, the front month wins,
    then the day-ahead, then the within-day price (like with like against the month-ahead),
    then the higher price, so the factor never depends on the order rows are read in.
    """

    from statistics import median

    since = now.date() - timedelta(days=BOARD_ANCHOR_LOOKBACK_DAYS)
    currencies = dict(DEMO_PRICE_HUBS)
    newest: dict[str, tuple[tuple, float]] = {}
    for hub, tenor, observed, price, currency, unit in _real_price_rows(
            session, since, now):
        if (tenor not in _REAL_PRICE_TENORS or not price or float(price) <= 0
                or (currency or currencies[hub]) != currencies[hub]
                or not str(unit or "").upper().endswith("/MWH")):
            continue
        key = (observed.date(), -_REAL_PRICE_TENORS.index(tenor), observed, float(price))
        if hub not in newest or key > newest[hub][0]:
            newest[hub] = (key, float(price))
    low, high = LEVEL_FACTOR_RANGE
    ratios = []
    for hub, (_key, real) in newest.items():
        if reference is not None:
            held = reference.get(hub)
        else:
            # The newest stored simulated close, however old: a paused demo still steps
            # its catch-up from there (only the real prices are limited to the lookback).
            last = _last_history(session, hub)
            held = float(last.price) if last is not None else None
        if held and held > 0:
            ratio = real / held
            if low <= ratio <= high:
                ratios.append(ratio)
    return float(median(ratios)) if ratios else 1.0


def _level_fold(session, now: datetime) -> float:
    """The gap between the real level and the stored closes still to fold in: exactly 1.0
    within :data:`LEVEL_DEADBAND`, else the whole of it (``_real_level_factor``)."""

    factor = _real_level_factor(session, now)
    return 1.0 if abs(factor - 1.0) <= LEVEL_DEADBAND else factor


def _fold_steps(gap: float, days: int) -> list[float]:
    """The multiplier of each of ``days`` new daily closes, oldest first: at most
    :data:`LEVEL_FOLD_STEP` more of the gap a gas day, until the whole of it is in."""

    if gap >= 1.0:
        return [min(gap, (1.0 + LEVEL_FOLD_STEP) ** k) for k in range(1, days + 1)]
    return [max(gap, (1.0 + LEVEL_FOLD_STEP) ** -k) for k in range(1, days + 1)]


def _banded_month_ahead(market, day: date, walked: dict[str, float]) -> dict[str, float]:
    """The day's month-ahead closes (hub -> price per MWh, native currency) held in the demo
    market's arbitrage band across hubs, exactly as its board prices the month
    (``DemoMarket.month_price`` with the day's anchors), rounded as stored."""

    market.set_anchors(day, walked)
    first = _month_start(day, 1)
    return {hub: round(market.month_price(hub, day, price, first), 3)
            for hub, price in walked.items()}


def _history_row(hub: str, price: float, day: date, observed: datetime) -> MarketObservationRecord:
    currency = dict(DEMO_PRICE_HUBS)[hub]
    front = _month_start(day, 1)
    return MarketObservationRecord(
        observation_id=f"demo-{hub}-ma-{day:%Y%m%d}",
        market_venue="Demo",
        product=f"{hub} month-ahead",
        price=price,
        unit=f"{currency}/MWh",
        currency=currency,
        period_start_utc=datetime(front.year, front.month, 1, tzinfo=UTC),
        period_end_utc=datetime.combine(_month_start(front, 1), datetime.min.time(), tzinfo=UTC),
        observed_at_utc=observed,
        source_system=SOURCE,
        source_reference="demo:history",
        freshness="end_of_day",
        quality_score=0.0,
        research_only=True,
        metadata_json={"hub": hub, "tenor": "month-ahead", "simulated": True,
                       **_native(hub, price)},
    )


def _roll_month_ahead(session, now: datetime, rng: random.Random) -> int:
    today = now.date()
    rows = []
    ttf_drift: dict[int, float] = {}
    last_ttf = _last_history(session, "TTF")
    if last_ttf is not None:
        # TTF's level at its last stored day, against which a following hub's basis is kept.
        ttf_drift[-1] = float(last_ttf.price) - _curve_price(
            "TTF", _month_start(_aware(last_ttf.observed_at_utc).date(), 1)
        )
    walked: dict[int, dict[str, float]] = {}
    gap = _level_fold(session, now)
    for hub, _currency in DEMO_PRICE_HUBS:
        # Every demo hub keeps its simulated series, a real price or not: a published daily
        # index states one product on one day, never a whole hub (2026-12-13: TTF, NBP, THE
        # and PVB had no simulated ladder at all beside one real row each).
        last = _last_history(session, hub)
        if last is None:
            # A hub added to the demo market after this store was seeded: its history from
            # the same window a fresh seed writes.
            last_day = today - timedelta(days=HISTORY_DAYS + 1)
            drift = 0.0
        else:
            last_day = _aware(last.observed_at_utc).date()
            drift = float(last.price) - _curve_price(hub, _month_start(last_day, 1))
        walk = rng if hub in ORIGINAL_DEMO_HUBS else random.Random(f"demo-walk-{hub}-{today}")
        basis = 0.0 if last is None else drift - ttf_drift.get(-1, drift)
        for back in range((today - last_day).days - 1, 0, -1):
            day = today - timedelta(days=back)
            front = _month_start(day, 1)
            if hub in ORIGINAL_DEMO_HUBS:
                drift = 0.97 * drift + walk.gauss(0, 0.35)
                if hub == "TTF":
                    ttf_drift[back] = drift
            else:
                basis = 0.9 * basis + walk.gauss(0, 0.05)
                drift = ttf_drift.get(back, _ttf_drift_on(session, day)) + basis
            walked.setdefault(back, {})[hub] = _curve_price(hub, front) + drift
    # The walk continues from the stored close (which carries the level); a gap beyond the
    # dead band is folded in over the new gas days, never in one step.
    for back, multiplier in zip(sorted(walked, reverse=True),
                                _fold_steps(gap, len(walked)), strict=True):
        walked[back] = {hub: price * multiplier for hub, price in walked[back].items()}
    market = _demo_market(_load_demo_market())
    for back in sorted(walked, reverse=True):
        day = today - timedelta(days=back)
        for hub, price in _banded_month_ahead(market, day, walked[back]).items():
            rows.append(_history_row(hub, price, day, now - timedelta(days=back)))
    # Only a day a real month-ahead close already states is left to the real row.
    covered = _real_close_days(session, today - timedelta(days=HISTORY_DAYS + 1))
    rows = _new_rows_only(session, [
        row for row in rows
        if (row.metadata_json["hub"], "month-ahead", _aware(row.observed_at_utc).date())
        not in covered
    ])
    session.add_all(rows)
    return len(rows)


#: The demo Henry Hub level (USD/MMBtu) and its winter premium; a walk around it.
HENRY_HUB_BASE = 3.30
HENRY_HUB_WINTER = 0.45


def _henry_hub_level(day: date) -> float:
    """Highest in mid-January, lowest in mid-July."""

    season = math.cos(2 * math.pi * (day.timetuple().tm_yday - 15) / 365)
    return HENRY_HUB_BASE + HENRY_HUB_WINTER * season


def _henry_hub_rows(today: date, now: datetime, days: int, last_price: float | None) -> list:
    """``days`` simulated Henry Hub spot closes up to yesterday, continuing ``last_price``."""

    walk = random.Random(f"demo-hh-{today - timedelta(days=days)}")
    first = today - timedelta(days=days + 1)
    drift = 0.0 if last_price is None else last_price - _henry_hub_level(first)
    rows = []
    for back in range(days, 0, -1):
        day = today - timedelta(days=back)
        drift = 0.96 * drift + walk.gauss(0, 0.06)
        price = round(max(1.0, _henry_hub_level(day) + drift), 3)
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        rows.append(
            MarketObservationRecord(
                observation_id=f"demo-HH-spot-{day:%Y%m%d}",
                market_venue="Demo",
                product="HH spot",
                price=price,
                unit="USD/MMBtu",
                currency="USD",
                period_start_utc=start,
                period_end_utc=start + timedelta(days=1),
                observed_at_utc=min(now, start + timedelta(hours=18)),
                source_system=SOURCE,
                source_reference="demo:henry-hub",
                freshness="end_of_day",
                quality_score=0.0,
                research_only=True,
                metadata_json={"hub": "HH", "tenor": "spot", "simulated": True},
            )
        )
    return rows


def _roll_henry_hub(session, now: datetime) -> int:
    """Append the simulated Henry Hub days a paused server missed; none once EIA is held."""

    real = (
        session.query(MarketObservationRecord.observation_id)
        .filter(MarketObservationRecord.source_system == "EIA")
        .filter(MarketObservationRecord.product == "HH spot")
        .first()
    )
    demo = MarketObservationRecord.source_reference == "demo:henry-hub"
    if real is not None:
        session.query(MarketObservationRecord).filter(demo).delete(synchronize_session=False)
        return 0
    today = now.date()
    last = (
        session.query(MarketObservationRecord)
        .filter(demo)
        .order_by(MarketObservationRecord.period_start_utc.desc())
        .first()
    )
    if last is None:
        gap, price = HISTORY_DAYS, None
    else:
        gap = (today - _aware(last.period_start_utc).date()).days - 1
        price = float(last.price)
    if gap <= 0:
        return 0
    rows = _henry_hub_rows(today, now, min(gap, HISTORY_DAYS), price)
    rows = _new_rows_only(session, rows)
    session.add_all(rows)
    return len(rows)


def _roll_fx(session, now: datetime) -> int:
    newest = _newest(
        session,
        FxObservationRecord.observed_at_utc,
        FxObservationRecord.source_system == SOURCE,
    )
    if newest is not None and now - newest < timedelta(hours=20):
        return 0
    today = now.date()
    rows = [
        FxObservationRecord(
            observation_id=f"demo-fx-{quote}-{today:%Y%m%d}",
            pair=f"EUR{quote}",
            base_currency="EUR",
            quote_currency=quote,
            rate=rate,
            rate_type="reference",
            value_date=(today - timedelta(days=1)).isoformat(),
            observed_at_utc=now,
            source_system=SOURCE,
            source_reference="demo:fx",
            freshness="daily",
            research_only=True,
        )
        for quote, rate in (("GBP", 0.853), ("USD", 1.087))
    ]
    rows = _new_rows_only(session, rows)
    session.add_all(rows)
    return len(rows)


#: Demo EUR reference rates and overnight benchmark fixings (simulated, flat): the same
#: figures the single demo FX row has always used, and benchmark levels of the right order.
DEMO_EUR_RATES = (("GBP", 0.853), ("USD", 1.087))
DEMO_BENCHMARKS = (("SONIA", "GBP", 3.75, "ACT/365F"), ("ESTR", "EUR", 1.90, "ACT/360"),
                   ("SOFR", "USD", 4.30, "ACT/360"))


def _demo_rate_rows(now: datetime, days: int) -> list:
    """Business-day demo FX reference rates and benchmark fixings for the last ``days`` days.

    Keyed by date, so a re-run adds only what is missing (``_new_rows_only``). Real ECB, BoE,
    ECB €STR or NY Fed rows retire them by pair or benchmark (``retire_simulated_series``).
    """

    rows: list = []
    today = now.date()
    for back in range(days, 0, -1):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        stamp = datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=15)
        for quote, rate in DEMO_EUR_RATES:
            rows.append(
                FxObservationRecord(
                    observation_id=f"demo-fx-h-{quote}-{day:%Y%m%d}",
                    pair=f"EUR{quote}",
                    base_currency="EUR",
                    quote_currency=quote,
                    rate=rate,
                    rate_type="reference",
                    value_date=day.isoformat(),
                    observed_at_utc=stamp,
                    source_system=SOURCE,
                    source_reference="demo:fx-history",
                    freshness="daily",
                    research_only=True,
                )
            )
        for benchmark, currency, rate_pct, day_count in DEMO_BENCHMARKS:
            rows.append(
                InterestRateObservationRecord(
                    observation_id=f"demo-{benchmark.lower()}-{day.isoformat()}",
                    benchmark_id=benchmark,
                    currency=currency,
                    value_date=day,
                    rate_pct=rate_pct,
                    day_count=day_count,
                    source_system=SOURCE,
                    source_reference="demo:rates",
                    ingested_at_utc=stamp,
                )
            )
    return rows


def _demo_expected_mwh(contract_name: str, hub: str, day: date, dcq: float,
                       now: datetime) -> float:
    """What the gas day expects a demo contract to deliver on ``day``: its daily quantity,
    capped by a demo outage at its source as ``application/gas_day.contract_lines`` caps it."""

    from eurogas_nexus.application.gas_day import outage_adjustments

    rows = [{"balancing_zone": row.balancing_zone, "facility_name": row.asset_name,
             "technical_capacity": row.technical_capacity,
             "unavailable_capacity": row.unavailable_capacity,
             "start_utc": row.event_start_utc, "end_utc": row.event_stop_utc,
             "event_id": row.message_id, "source_reference": row.source_reference}
            for row in _demo_outages(now)]
    found = outage_adjustments(contract_name, hub, day, rows)
    cut = max((item.share * item.day_share for item in found), default=0.0)
    return float(dcq) * (1.0 - cut)


def _demo_outages(now: datetime, suffix: str = "") -> list:
    """The two fictional outages: the Norwegian-shelf field out since 75 hours before ``now``
    for six days (so the landings over its days are held), the export line since 30 hours
    before ``now`` for three days."""

    rows = []
    for message_id, asset, zone, technical, unavailable, kind, hours_ago, reason, days in (
        # A Norwegian-shelf field landing in Britain: an asked report about Norwegian outages
        # attributes it (``reports.sections.norwegian_basis``), as it would a real one.
        # Stated in GWh/d, as the operator publishes it: the one exact figure (no mcm/d beside
        # it at an assumed calorific value). 563.16 of 758.1 GWh/d is the 52 of 70 the
        # demo's other figures (the capped supply line) are built on.
        ("demo-umm-1", "Haldor field, Norwegian shelf", "NBP", 758.1, 563.16, "unplanned", 75,
         "Compressor trip", 6),
        ("demo-umm-2", "Kestrel export line", "TTF", 433.2, 97.47, "planned", 30,
         "Valve maintenance", 3),
    ):
        message_id = f"{message_id}{suffix}"
        start = now - timedelta(hours=hours_ago)
        # The unplanned outage runs for days, but its message is news: the operator's
        # latest word on it is three hours old, so the strip shows it and the roll-forward
        # revises it after DEMO_OUTAGE_REVISION.
        published = start if kind == "planned" else now - timedelta(hours=min(hours_ago, 3))
        rows.append(RemitUmmRecord(
            record_id=f"{message_id}:1", message_id=message_id, version=1,
            published_at_utc=published, event_status="active", unavailability_type=kind,
            event_start_utc=start, event_stop_utc=start + timedelta(days=days), asset_name=asset,
            asset_eic=f"DEMO-{message_id}", asset_type="production", balancing_zone=zone,
            direction="entry", unit=DEMO_OUTAGE_UNIT, technical_capacity=technical,
            available_capacity=technical - unavailable, unavailable_capacity=unavailable,
            **_outage_daily(unavailable), reason=reason, market_participant="Field operator",
            remarks="Operator message.",
            source_system="DEMO", source_reference="demo:umm", ingested_at_utc=now,
        ))
    return rows


#: The unit the demo's outage messages are stated in.
DEMO_OUTAGE_UNIT = "GWh/d"


def _outage_daily(unavailable: float) -> dict[str, float | None]:
    """A demo message's daily figures as the product converts any message
    (``remit_umm.daily_figure``): stated in GWh/d, it has no mcm/d figure, since the product
    assumes no calorific value (acceptance 2026-12-03: the seed stored 52 mcm/d beside 563
    GWh/d at its own 10.83, so the alert said 552-563 GWh/d and the drawer 51-52 mcm/d)."""

    from eurogas_nexus.domain.observations.remit_umm import daily_figure

    figure = daily_figure(DEMO_OUTAGE_UNIT, unavailable)
    return {"unavailable_mcm_d": figure.mcm_d, "unavailable_gwh_d": figure.gwh_d}


def _roll_vessels(session, now: datetime) -> int:
    """Sail the simulated vessels again from ``now`` once any of them has arrived."""

    rows = session.query(LngCargoRecord).filter(
        LngCargoRecord.source_system == SIMULATED_VESSEL_SOURCE
    )
    if not rows.count():
        return 0  # none seeded, or retired by a real feed
    if all((row.eta_utc and _aware(row.eta_utc) > now) for row in rows):
        return 0
    rows.delete(synchronize_session=False)
    _seed_simulated_vessels(session, now)
    return len(SIMULATED_VESSELS)


#: A demo outage is news for six hours after it is published (the situational strip's urgent
#: window, BREAKING_WINDOW_MS in the web client). The demo revises its unplanned outage a little
#: sooner, so a demo opened at any hour shows one live urgent item, marked as demo data.
DEMO_OUTAGE_REVISION = timedelta(hours=5)


def _roll_outages(session, now: datetime) -> int:
    """Keep the fictional outages current.

    When every demo outage has ended (a paused server), the pair is published again from now.
    While the unplanned one runs, a new version of its message is published whenever the
    newest is older than :data:`DEMO_OUTAGE_REVISION`: the same event, its size nudged by one
    GWh/d (10) either way, as an operator's revision would. Only ``DEMO`` messages are touched.
    """

    newest_stop = _newest(
        session, RemitUmmRecord.event_stop_utc, RemitUmmRecord.source_system == "DEMO"
    )
    if newest_stop is None:
        return 0
    if newest_stop <= now:
        rows = _new_rows_only(session, _demo_outages(now, suffix=f"-{now:%Y%m%d}"))
        session.add_all(rows)
        return len(rows)
    latest = (
        session.query(RemitUmmRecord)
        .filter(RemitUmmRecord.source_system == "DEMO")
        .filter(RemitUmmRecord.unavailability_type == "unplanned")
        .order_by(RemitUmmRecord.published_at_utc.desc(), RemitUmmRecord.version.desc())
        .first()
    )
    if latest is None or _aware(latest.event_stop_utc) <= now:
        return 0
    if now - _aware(latest.published_at_utc) < DEMO_OUTAGE_REVISION:
        return 0
    from sqlalchemy import func

    version = (
        session.query(func.max(RemitUmmRecord.version))
        .filter(RemitUmmRecord.message_id == latest.message_id)
        .scalar()
    ) + 1
    unavailable = latest.unavailable_capacity + (10.0 if version % 2 else -10.0)
    session.add(RemitUmmRecord(
        record_id=f"{latest.message_id}:{version}", message_id=latest.message_id,
        version=version, published_at_utc=now, event_status="active",
        unavailability_type=latest.unavailability_type, event_start_utc=latest.event_start_utc,
        event_stop_utc=latest.event_stop_utc, asset_name=latest.asset_name,
        asset_eic=latest.asset_eic, asset_type=latest.asset_type,
        balancing_zone=latest.balancing_zone, direction=latest.direction, unit=latest.unit,
        technical_capacity=latest.technical_capacity,
        available_capacity=latest.technical_capacity - unavailable,
        unavailable_capacity=unavailable, **_outage_daily(unavailable), reason=latest.reason,
        market_participant=latest.market_participant,
        remarks="Operator message, revised.", source_system="DEMO",
        source_reference="demo:umm", ingested_at_utc=now,
    ))
    return 1


def _roll_deliveries(session, now: datetime, rng: random.Random) -> int:
    from sqlalchemy import func

    from eurogas_nexus.domain.market.gas_day import gas_day_label

    # The current gas day, not the calendar day: its row is the nomination the demo gas day
    # records (between midnight and 06:00 CET the two differ).
    today = date.fromisoformat(gas_day_label(now))
    written = 0
    for cid, _name, point, _hub, dcq, *_rest in CONTRACTS:
        if session.get(UpstreamResourceContractRecord, cid) is None:
            continue  # a tester removed it: leave it removed
        # Up to yesterday: today's row is the nomination the demo gas day records.
        last = (
            session.query(func.max(ContractDeliveryRecord.gas_day))
            .filter(ContractDeliveryRecord.contract_id == cid)
            .filter(ContractDeliveryRecord.gas_day < today)
            .scalar()
        )
        if last is None:
            continue
        # A day whose allocation was still pending gets it now, as a TSO allocation arrives.
        for row in (
            session.query(ContractDeliveryRecord)
            .filter(ContractDeliveryRecord.contract_id == cid)
            .filter(ContractDeliveryRecord.source_system == "DEMO")
            .filter(ContractDeliveryRecord.allocated_mwh.is_(None))
            .filter(ContractDeliveryRecord.gas_day < today - timedelta(days=1))
        ):
            row.allocated_mwh = round((row.nominated_mwh or dcq) * (1 + rng.gauss(0, 0.01)), 1)
            row.updated_at_utc = now
        for back in range((today - last).days - 1, 0, -1):
            day = today - timedelta(days=back)
            nominated = dcq * (1 + rng.uniform(-0.04, 0.04))
            allocated = nominated * (1 + rng.gauss(0, 0.01))
            if cid == "demo-haldor-24" and back <= 7:
                allocated = nominated * 0.88
            session.add(
                ContractDeliveryRecord(
                    contract_id=cid,
                    gas_day=day,
                    nominated_mwh=round(nominated, 1),
                    allocated_mwh=None if back == 1 else round(allocated, 1),
                    tso="Transmission operator",
                    point=point,
                    source_system="DEMO",
                    source_reference="demo:deliveries",
                    updated_at_utc=now,
                )
            )
            written += 1
    return written


#: The input classes a seed or roll-forward of the demo desk changes.
DEMO_INPUT_CLASSES = ("prices", "fx", "rates", "tariffs", "outages", "book", "assumptions")


def evaluate_demo_desk(now: datetime, reason: str) -> dict:
    """Note what the demo seed or roll-forward changed and run the scheduled evaluation.

    The demo image runs no data-operations scheduler (the one that calls ``run_due`` on a
    customer runtime), so without this the demo was never evaluated after start-up or a
    roll-forward ("not evaluated yet", 2026-11-19). Its own transactions; a failure is
    reported, never raised: the demo still starts.
    """

    from eurogas_nexus.application.opportunities.schedule import note_input_changed, run_due

    try:
        with get_session_factory()() as session:
            for input_class in DEMO_INPUT_CLASSES:
                note_input_changed(session, input_class, reason=f"demo {reason}", at_utc=now)
            session.commit()
        with get_session_factory()() as session:
            result = run_due(session, now_utc=now)
            session.commit()
    except Exception as exc:  # noqa: BLE001 - the demo starts even if the evaluation fails
        return {"status": "failed", "error_type": type(exc).__name__}
    evaluation = result.get("evaluation") or {}
    return {
        "status": result["status"],
        "evaluation_status": evaluation.get("status"),
        "counts": evaluation.get("counts"),
    }


def describe_reseed_removed(removed: dict[str, list[str]]) -> str:
    """The operator's line for what a re-seed removed beyond the demo rows (count and ids)."""

    if not removed:
        return "Re-seed removed no tester rows that depended on demo rows."
    lines = ["Re-seed removed tester rows that depended on demo rows (policy: the re-seed "
             "replaces the demo desk):"]
    for table in sorted(removed):
        ids = removed[table]
        shown = ", ".join(ids[:25]) + (f", ... (+{len(ids) - 25})" if len(ids) > 25 else "")
        lines.append(f"  {table}: {len(ids)} ({shown})")
    return "\n".join(lines)


def describe_seed_failure(exc: BaseException) -> str:
    """One loud message for a failed seed: the database's own words, so the blocking
    constraint and table are visible (``violates foreign key constraint "x" on table "y"``)."""

    detail = getattr(exc, "orig", None) or exc
    return (
        "DEMO SEED FAILED and was rolled back (the simulated series cleared in batches before "
        "the failure stay cleared until the roll-forward writes them again): "
        f"{type(exc).__name__}: {detail}\n"
        "A row the seed must delete is still referenced (constraint and table above). "
        "Delete that row, or its dependants, in the database and change "
        "EUROGAS_NEXUS_DEMO_RESET_TOKEN again."
    )


def main(argv: list[str] | None = None) -> int:
    import argparse

    if not simulated_sources_allowed():
        print("refused: simulated sources are not allowed in this environment", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--roll-forward",
        action="store_true",
        help="only extend the simulated series to now (keeps every stored row and edit)",
    )
    parser.add_argument(
        "--retire-simulated",
        action="store_true",
        help="only remove the simulated fundamentals that real public data now covers",
    )
    parser.add_argument("--now", help="clock override, ISO 8601 (tests and rehearsals)")
    args = parser.parse_args(argv)
    if args.retire_simulated:
        with get_session_factory()() as session:
            removed = retire_simulated_series(session)
            session.commit()
        print(json.dumps({"ok": True, "sources": {
            name: {"records": rows} for name, rows in removed.items()
        }, "removed": removed}, sort_keys=True))
        return 0
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    if args.roll_forward:
        with get_session_factory()() as session:
            counts = roll_forward(session, now)
            session.commit()
        print("Demo desk rolled forward: " + json.dumps(counts, sort_keys=True))
        print("Opportunity evaluation: " + json.dumps(evaluate_demo_desk(now, "roll-forward")))
        return 0
    with get_session_factory()() as session:
        try:
            sizing = seed(session, now)
        except Exception as exc:
            session.rollback()
            print(describe_seed_failure(exc), file=sys.stderr, flush=True)
            return 1
        print(describe_reseed_removed(session.info.get("demo_reseed_removed") or {}), flush=True)
        session.commit()
        # The LNG book from its date (completed, in progress, upcoming): written by the demo's
        # own entry points (here and the roll-forward), not by ``seed`` itself, so the seeded
        # desk the product's tests read stays what they were written against.
        book = roll_demo_book(session, now)
        removed = retire_simulated_series(session)
        session.commit()
    print("Demo book: " + json.dumps(book, sort_keys=True))
    print("Opportunity evaluation: " + json.dumps(evaluate_demo_desk(now, "seed")))
    if removed:
        print("Simulated series replaced by stored real data: " + json.dumps(removed))
    for cpty, row in sizing.items():
        print(
            f"{cpty} {row['name']}: net {row['net']:,} vs limit {row['limit']:,.0f} ({row['why']})"
        )
    print("Demo desk seeded. Set EUROGAS_NEXUS_DEMO_MARKS=true to value it.")
    return 0




# ---------------------------------------------------------------------------
# The demo market: every product of every demo hub (scripts/demo/demo_market.py)
# ---------------------------------------------------------------------------

#: Fixed (dated) months, quarters, seasons and years are kept as closes for this many recent
#: days; the rolling Q+1/S+1/Cal+1 series carry the long history backtests and z-scores need.
FIXED_PRODUCT_HISTORY_DAYS = 30
#: Board quotes older than this are removed by the roll-forward (only the demo's own).
DEMO_QUOTE_KEEP_DAYS = 3
_BOARD_PROMPT = (("WD", "within_day"), ("DA", "day_ahead"), ("WE", "weekend"),
                 ("BOM", "balance_of_month"))
_BOARD_CURVE = (
    *(f"M+{n}" for n in range(1, 13)),
    *(f"Q+{n}" for n in range(1, 5)),
    "S+1", "S+2", "Cal+1", "Cal+2",
)
_PROMPT_TENOR = {"WD": "within-day", "DA": "day-ahead", "WE": "weekend", "BOM": "bom"}


_DEMO_MARKET_MODULE = None


def _load_demo_market():
    global _DEMO_MARKET_MODULE
    if _DEMO_MARKET_MODULE is not None:
        return _DEMO_MARKET_MODULE
    import importlib.util

    path = Path(__file__).with_name("demo_market.py")
    spec = importlib.util.spec_from_file_location("demo_market", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("demo_market", module)
    spec.loader.exec_module(module)
    _DEMO_MARKET_MODULE = module
    return module


_DEMO_BOOK_MODULE = None


def _load_demo_book():
    """The rolling LNG book (``demo_book.py``), loaded once beside this script."""

    global _DEMO_BOOK_MODULE
    if _DEMO_BOOK_MODULE is None:
        import importlib.util

        path = Path(__file__).with_name("demo_book.py")
        spec = importlib.util.spec_from_file_location("demo_book", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("demo_book", module)
        spec.loader.exec_module(module)
        # The programme's sizes are the desk's declared scale, stated once above.
        module.SCALE = DESK_SCALE
        _DEMO_BOOK_MODULE = module
    return _DEMO_BOOK_MODULE


def roll_demo_book(session, now: datetime) -> dict[str, int]:
    """Age the demo LNG book to ``now`` and add what is now upcoming (``demo_book.roll_book``);
    the regas cases are kept openable too. Idempotent; testers' rows are kept."""

    import types

    counts = {"gas_days_backfilled": backfill_demo_gas_days(session, now),
              "gas_days_closed": close_demo_gas_days(session, now)}
    counts.update(_load_demo_book().roll_book(session, now, types.SimpleNamespace(**globals())))
    counts.update(refresh_demo_regas_cases(session, now))
    return counts


def _native_price(hub: str, price_per_mwh: float) -> float:
    native = _native(hub, price_per_mwh).get("native")
    return float(native["price"]) if native else price_per_mwh


_DELIVERY_CACHE: dict[tuple[str, date], object] = {}


def _delivery(code: str, day: date):
    key = (code, day)
    if key not in _DELIVERY_CACHE:
        _DELIVERY_CACHE[key] = _resolve_delivery(code, day)
    return _DELIVERY_CACHE[key]


def _resolve_delivery(code: str, day: date):
    """The product's delivery on ``day``; ``None`` where it has none (BOM on a month's last day)."""

    from eurogas_nexus.domain.market.products import ProductCodeError, resolve_product

    try:
        period = resolve_product(code, day)
    except ProductCodeError:
        return None
    start = datetime.combine(period.first_gas_day, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(period.last_gas_day + timedelta(days=1), datetime.min.time(),
                           tzinfo=UTC)
    return period, start, end


def _outage_days(session) -> list[tuple[date, date]]:
    """Days covered by the demo's unplanned outages in the NBP zone (the O1 case)."""

    rows = (
        session.query(RemitUmmRecord.event_start_utc, RemitUmmRecord.event_stop_utc)
        .filter(RemitUmmRecord.source_system == "DEMO",
                RemitUmmRecord.unavailability_type == "unplanned",
                RemitUmmRecord.balancing_zone == "NBP")
        .all()
    )
    return [(_aware(start).date(), _aware(stop).date()) for start, stop in rows]


def _month_ahead_history(session, hub: str, since: date) -> dict[date, tuple[float, datetime]]:
    rows = (
        session.query(MarketObservationRecord.price, MarketObservationRecord.observed_at_utc)
        .filter(MarketObservationRecord.source_system == SOURCE,
                MarketObservationRecord.source_reference == "demo:history",
                MarketObservationRecord.product == f"{hub} month-ahead",
                MarketObservationRecord.observed_at_utc
                >= datetime.combine(since, datetime.min.time(), tzinfo=UTC))
        .all()
    )
    return {_aware(observed).date(): (float(price), _aware(observed)) for price, observed in rows}


def _close_row(hub, currency, tenor_key, label, kind, price, observed, start, end, day, case):
    metadata = {"hub": hub, "tenor": tenor_key, "simulated": True, "product_label": label,
                "product_kind": kind, "demo_market": "v1", **_native(hub, price)}
    if case:
        metadata["demo_planted_case"] = case
    return dict(
        observation_id=f"demo-mkt-{hub}-{tenor_key}-{day:%Y%m%d}"[:128],
        market_venue="Demo",
        product=f"{hub} {label}",
        price=round(price, 4),
        unit=f"{currency}/MWh",
        currency=currency,
        period_start_utc=start,
        period_end_utc=end,
        observed_at_utc=observed,
        source_system=SOURCE,
        source_reference="demo:market",
        source_record_id=None,
        freshness="end_of_day",
        quality_score=0.0,
        research_only=True,
        metadata_json=metadata,
    )


def demo_route_costs() -> dict[tuple[str, str], float]:
    """The cheapest route cost (EUR/MWh) between the demo's graph hubs over the simulated
    tariffs alone (``SIMULATED_TARIFFS``, the shipped market-area graph, ``cheapest_route``):
    what the demo market holds its hubs' prices against (``DemoMarket.arbitrage_free``)."""

    global _ROUTE_COSTS
    if _ROUTE_COSTS is not None:
        return _ROUTE_COSTS
    from eurogas_nexus.application.route_tariff_cost import cheapest_route
    from eurogas_nexus.domain.market.fx_forward import Delivery
    from eurogas_nexus.reference_data.network_adjacency import shipped_market_area_graph

    graph = shipped_market_area_graph()
    rows = _simulated_tariffs.route_cost_rows()
    delivery = Delivery(date(2026, 12, 1), date(2026, 12, 31), "month", "Dec-26")
    hubs = [hub for hub, _currency in DEMO_PRICE_HUBS if graph.hub_for(hub)]
    costs: dict[tuple[str, str], float] = {}
    for buy in hubs:
        for sell in hubs:
            if buy == sell:
                continue
            choice = cheapest_route(buy, sell, delivery, rows, graph=graph)
            if choice.chosen.complete and choice.chosen.total is not None:
                costs[(buy, sell)] = round(float(choice.chosen.total), 6)
    _ROUTE_COSTS = costs
    return costs


_ROUTE_COSTS: dict[tuple[str, str], float] | None = None


def _demo_market(market_module):
    return market_module.DemoMarket(_curve_price, eur_per_mwh_to_native=_native_price,
                                    route_costs=demo_route_costs())


def _planted(market_module, hub: str, tenor_key: str, day: date) -> str | None:
    if tenor_key == "day-ahead" and hub == "NBP" and market_module.l1_planted(day):
        return "L1-nbp-over-ttf-da"
    if tenor_key == "within-day" and hub == "TTF" and market_module.w1_planted(day):
        return "W1-ttf-wd-over-da"
    return None


def demo_market_rows(session, now: datetime, days: int) -> tuple[list, list]:
    """Closes (history) of every demo hub's products for the last ``days`` and the board of
    the current gas day.

    Derived from the stored month-ahead history (``demo:history``); a hub a provider prices
    is skipped, as its month-ahead is. Each day is priced across all hubs at once (the
    arbitrage band holds hubs against each other). Returns (observation rows, quote rows):
    quotes are the board of the current gas day (``demo_board_rows``).
    """

    market_module = _load_demo_market()
    market = _demo_market(market_module)
    today = now.date()
    since = today - timedelta(days=days + 1)
    outages = _outage_days(session)
    closes: list = []
    histories = {
        (hub, currency): _month_ahead_history(session, hub, since)
        for hub, currency in DEMO_PRICE_HUBS
    }
    histories = {key: value for key, value in histories.items() if value}
    if not histories:
        return [], []
    newest = max(max(history) for history in histories.values())
    # Closes rebuilt from the stored history are at its level, as the board and the curve are:
    # the level is the stored closes' own (``_level_fold``).
    factor = 1.0
    for day in sorted({day for history in histories.values() for day in history}):
        anchors = {hub: history[day][0] * factor for (hub, _c), history in histories.items()
                   if day in history}
        market.set_anchors(day, anchors)
        outage = any(first <= day <= last for first, last in outages)
        prompts = market.prompts(day, anchors, outage=outage)
        for (hub, currency), history in histories.items():
            if day not in history:
                continue
            month_ahead, observed = history[day]
            month_ahead *= factor
            prompt = prompts[hub]
            for code, tenor_key in _PROMPT_TENOR.items():
                delivery = _delivery(code, day)
                if delivery is None:
                    continue
                period, start, end = delivery
                closes.append(_close_row(hub, currency, tenor_key, code, period.kind,
                                         prompt[tenor_key], observed, start, end, day,
                                         _planted(market_module, hub, tenor_key, day)))
            for code, tenor_key in (("Q+1", "q+1"), ("S+1", "s+1"), ("Cal+1", "cal+1")):
                delivery = _delivery(code, day)
                if delivery is None:
                    continue
                period, start, end = delivery
                price = market.strip(hub, day, month_ahead, period.first_gas_day,
                                     period.last_gas_day)
                closes.append(_close_row(hub, currency, tenor_key, code, period.kind, price,
                                         observed, start, end, day, None))
            if (newest - day).days < FIXED_PRODUCT_HISTORY_DAYS:
                # Every contract the board lists keeps a daily history under its own name
                # (``TTF Jan-27``), months as well as strips, priced as the board prices it,
                # so its price chart has no gap and no step to today's quote.
                for code in (*(f"M+{n}" for n in range(1, 13)), "Q+1", "Q+2", "Q+3", "Q+4",
                             "S+1", "S+2", "Cal+1", "Cal+2"):
                    delivery = _delivery(code, day)
                    if delivery is None:
                        continue
                    period, start, end = delivery
                    price = market.strip(hub, day, month_ahead, period.first_gas_day,
                                         period.last_gas_day)
                    closes.append(_close_row(hub, currency, period.label.lower(), period.label,
                                             period.kind, price, observed, start, end, day,
                                             "T1-cegh-winter-over-summer"
                                             if hub == "CEGH" and period.kind == "season"
                                             else None))
    board_anchors = {
        (hub, currency): _board_anchor(history, factor)
        for (hub, currency), history in histories.items()
    }
    fed = demo_exchange_feed_running(session, now)
    # A close a real row states for the same hub, product and day is the real row's alone.
    covered = _real_close_days(session, since)
    closes = [row for row in closes
              if (row["metadata_json"]["hub"], row["metadata_json"]["tenor"],
                  _aware(row["observed_at_utc"]).date()) not in covered]
    return closes, demo_board_rows(market_module, market, board_anchors, now, outages, fed=fed)


#: How far back the demo exchange feed looks for the month-ahead its board is priced from.
BOARD_ANCHOR_LOOKBACK_DAYS = 10


def _board_anchor(history: dict, factor: float) -> tuple[float, datetime]:
    """The newest stored month-ahead ``(price, observed)`` times ``factor`` (1.0: the stored
    closes carry the level, ``_level_fold``)."""

    price, observed = history[max(history)]
    return price * factor, observed


def demo_board_now(session, now: datetime) -> list:
    """The whole demo board of the gas day at ``now``, as quote rows that are not stored.

    Every hub and product of the board (none left to the feed), priced by the demo market
    (``demo_market.DemoMarket``) from each hub's newest stored month-ahead, exactly as the
    roll-forward prices it: the prices the demo exchange feed (``exchange_feed.py``) quotes
    around, so its ticks stay on the demo market's own curve and inside its arbitrage band.
    Empty when no month-ahead history is stored. Simulated, like everything here.
    """

    market_module = _load_demo_market()
    market = _demo_market(market_module)
    since = now.date() - timedelta(days=BOARD_ANCHOR_LOOKBACK_DAYS)
    anchors = {}
    for hub, currency in DEMO_PRICE_HUBS:
        history = _month_ahead_history(session, hub, since)
        if history:
            anchors[(hub, currency)] = _board_anchor(history, 1.0)
    if not anchors:
        return []
    return demo_board_rows(market_module, market, anchors, now, _outage_days(session), fed=set())


def _board_day(now: datetime) -> date:
    """The gas day the desk trades on at ``now`` (a gas day starts at 06:00 CET/CEST)."""

    from eurogas_nexus.domain.market.gas_day import gas_day_label

    return date.fromisoformat(gas_day_label(now))


def demo_board_rows(
    market_module, market, last_closes, now: datetime, outages, fed: set[str] | None = None
) -> list:
    """The board of the gas day the desk trades on at ``now`` (gas day D).

    On D the desk reads D's prompt: WD is gas day D, DA the next product the market quotes
    (Monday's on a Friday), WE and BOM as the calendar has them, and the curve. Each hub's
    month-ahead for D is its newest stored close carried forward (the day's move is not
    known yet). WD and DA are written once per roll-forward (``stamp``, the snapshot's minute),
    each with a small intraday move from their own stream and a running "last" inside the
    bid and offer; the curve products once per day. ``last_closes``: (hub, currency) ->
    (month-ahead, observed) of the newest stored day.
    """

    board_day = _board_day(now)
    stamp = f"{now:%Y%m%d%H%M}"
    anchors: dict[str, float] = {}
    currencies: dict[str, str] = {}
    for (hub, currency), (month_ahead, observed) in last_closes.items():
        anchors[hub] = _carried_month_ahead(hub, month_ahead, _aware(observed).date(),
                                            board_day)
        currencies[hub] = currency
    market.set_anchors(board_day, anchors)
    outage = any(first <= board_day <= last for first, last in outages)
    prompts = market.prompts(board_day, anchors, outage=outage)
    quotes: list = []
    fed = fed or set()  # the hubs the demo exchange feed quotes now
    for hub, month_ahead in anchors.items():
        currency = currencies[hub]
        for code, kind in _BOARD_PROMPT:
            delivery = _delivery(code, board_day)
            if delivery is None or (hub in fed and code in FEED_PROMPT):
                continue
            _period, start, end = delivery
            mid = prompts[hub][_PROMPT_TENOR[code]]
            running = code in RUNNING_PROMPT
            if running:
                mid += market_module.live_noise(hub, code, board_day, stamp)
            quotes.append(_quote_row(
                market, hub, currency, code, code, kind, mid, start, end, now, board_day,
                stamp=stamp if running else None,
                planted=_planted(market_module, hub, _PROMPT_TENOR[code], board_day),
                last=market_module.live_noise(hub, f"{code}-last", board_day, stamp, 0.01, 0.02)
                if running else None,
            ))
        for code in _BOARD_CURVE:
            delivery = _delivery(code, board_day)
            if delivery is None:
                continue
            period, start, end = delivery
            price = market.strip(hub, board_day, month_ahead, period.first_gas_day,
                                 period.last_gas_day)
            quotes.append(_quote_row(market, hub, currency, code, period.label, period.kind,
                                     price, start, end, now, board_day))
    return quotes


#: Prompt products written at every roll-forward (a running snapshot), not once a day.
RUNNING_PROMPT = frozenset({"WD", "DA"})
#: Prompt products the demo exchange feed quotes while it quotes a hub, which the board then
#: leaves to it (``exchange_feed.PROMPT_PRODUCTS``): a once-a-day board quote of weekend or
#: balance-of-month beside the feed's would go stale (live demo, 14 Dec 2026). Without the
#: feed the board quotes them as before, so the seeded desk's prices are unchanged.
FEED_PROMPT = frozenset({"WD", "DA", "WE", "BOM"})
#: The demo start-up setting for the continuous demo exchange feed (``scripts/demo/
#: exchange_feed.py``): on unless it says off, the one meaning the start-up, the feed and the
#: roll-forward use.
EXCHANGE_FEED_SETTING = "EUROGAS_NEXUS_DEMO_EXCHANGE_FEED"
#: The feed's own quotes (``exchange_feed.run_continuous`` writes them through the tick
#: ingestion), and how recent its last one must be for it to count as quoting a hub now.
EXCHANGE_FEED_REFERENCE = "feed:simulated-exchange"
EXCHANGE_FEED_FRESH = timedelta(minutes=5)


def demo_exchange_feed_running(session=None, now: datetime | None = None) -> set[str] | bool:
    """Whether the continuous demo exchange feed owns today's WD and DA quotes, and for which hubs.

    Without a session: whether the feed is on (it is unless the setting says off). With one:
    the hubs the feed has quoted in the last :data:`EXCHANGE_FEED_FRESH` before ``now``. Outside
    its session (07:00-19:00 CET, or all day in the demo's 24-hour session), or before its
    first tick, that is none, and the roll-forward's snapshot keeps the board quoted.
    """

    import os

    value = (os.environ.get(EXCHANGE_FEED_SETTING) or "on").strip().lower()
    on = value not in {"off", "false", "0", "no"}
    if session is None or not on:
        return on if session is None else set()
    from eurogas_nexus.db.models import MarketQuoteRecord

    moment = _aware(now or datetime.now(UTC))
    rows = (
        session.query(MarketQuoteRecord.hub)
        .filter(MarketQuoteRecord.source_reference == EXCHANGE_FEED_REFERENCE)
        .filter(MarketQuoteRecord.observed_at_utc >= moment - EXCHANGE_FEED_FRESH)
        .distinct()
        .all()
    )
    return {hub for (hub,) in rows}


def _quote_row(market, hub, currency, code, label, kind, mid, start, end, now, day, *,
               stamp=None, planted=None, last=None):
    from eurogas_nexus.domain.market.products import board_tenor
    from eurogas_nexus.domain.market.units import HUB_NATIVE_PRICE_UNIT

    bid, native_mid, ask = market.quote(hub, mid, kind)
    native_unit = HUB_NATIVE_PRICE_UNIT.get(hub) or f"{currency}/MWh"
    per_mwh = (lambda value: value) if native_unit.endswith("/MWh") else (
        lambda value: value * mid / _native_price(hub, mid)
    )
    native_last = native_mid
    if last is not None:
        # The running "last": a trade inside the bid and offer, on the tick.
        tick = market_tick(hub)
        native_last = min(max(market.quote(hub, mid + last, kind)[1], bid), ask)
        native_last = round(round(native_last / tick) * tick, 3 if tick < 0.01 else 2)
    observed = now - timedelta(minutes=5)
    suffix = f"{day:%Y%m%d}" if stamp is None else stamp
    metadata = {
        "simulated": True, "demo_market": "v1", "product_label": label,
        "product_kind": kind, "rolling_code": code, "native_unit": native_unit,
        "native_bid": bid, "native_ask": ask, "native_mid": native_mid,
        "native_last": native_last, "tick": market_tick(hub), "trading_day": day.isoformat(),
    }
    # The tradable depth over the gas day the simulated hub states (demo_market.DEPTH_GWH_D),
    # apart from the clip shown at the touch (the quote's quantity).
    depth = _load_demo_market().tradable_depth_of(hub, code)
    metadata.update(dict.fromkeys(_tradable_depth_keys(), depth))
    if planted:
        metadata["demo_planted_case"] = planted
    return dict(
        quote_id=f"demo-q-{hub}-{label}-{suffix}".replace(" ", "")[:128],
        source_system=SOURCE,
        source_record_id=None,
        venue="Demo",
        instrument_id=f"{hub}:{label}",
        hub=hub,
        # The board and the market context match quotes by tenor key (``day-ahead``,
        # ``month-ahead``, ``jan-27``), the one rule the tick intake and the screen import
        # store under (``products.board_tenor``); the desk label (DA, Jan-27) travels in the
        # metadata and the instrument id (``TTF:DA``).
        product=board_tenor(code, kind, label),
        delivery_start_utc=start,
        delivery_end_utc=end,
        bid_price=round(per_mwh(bid), 4),
        ask_price=round(per_mwh(ask), 4),
        last_price=round(per_mwh(native_last), 4),
        bid_quantity_mwh=_load_demo_market().clip_of(hub),
        ask_quantity_mwh=_load_demo_market().clip_of(hub),
        currency=currency,
        unit="MWh",
        observed_at_utc=observed,
        received_at_utc=observed,
        source_reference="demo:market",
        freshness="simulated",
        quality_score=0.0,
        simulated=True,
        metadata_json=metadata,
    )


def _tradable_depth_keys() -> tuple[str, ...]:
    from eurogas_nexus.domain.market.feed import TRADABLE_DEPTH_KEYS

    return tuple(TRADABLE_DEPTH_KEYS.values())


def market_tick(hub: str) -> float:
    return _load_demo_market().tick_of(hub)


def _insert_new(session, model, key: str, rows: list[dict]) -> list[dict]:
    from sqlalchemy import insert

    column = getattr(model, key)
    ids = [row[key] for row in rows]
    stored: set = set()
    for offset in range(0, len(ids), 500):
        chunk = ids[offset : offset + 500]
        stored.update(value for (value,) in session.query(column).filter(column.in_(chunk)))
    fresh = [row for row in rows if row[key] not in stored]
    for offset in range(0, len(fresh), 2000):
        session.execute(insert(model), fresh[offset : offset + 2000])
    return fresh


def _demo_market_gap(session, now: datetime) -> int:
    """Days the demo market's closes lag ``now`` (the whole history when it has none)."""

    newest = _newest(session, MarketObservationRecord.observed_at_utc,
                     MarketObservationRecord.source_system == SOURCE,
                     MarketObservationRecord.source_reference == "demo:market")
    if newest is None:
        return HISTORY_DAYS
    # Each hub's own newest close counts: a hub whose ladder was held back (or joined later)
    # is written from its own last day, or from the start of the history when it has none.
    # Rows are keyed, so the days other hubs hold are not repeated.
    gap = 1
    for hub, _currency in DEMO_PRICE_HUBS:
        last = _newest(session, MarketObservationRecord.observed_at_utc,
                       MarketObservationRecord.source_system == SOURCE,
                       MarketObservationRecord.source_reference == "demo:market",
                       MarketObservationRecord.product.like(f"{hub} %"))
        if last is None:
            return HISTORY_DAYS
        gap = max(gap, (now.date() - last.date()).days + 1)
    return min(HISTORY_DAYS, gap)


def seed_demo_market(session, now: datetime, days: int = HISTORY_DAYS) -> dict[str, int]:
    """Write the demo market (closes and the board) for the last ``days``; keyed, idempotent."""

    from eurogas_nexus.db.models import MarketQuoteRecord

    closes, quotes = demo_market_rows(session, now, days)
    # Some 30 000 rows on a fresh seed: core inserts of the rows not yet stored, not ORM
    # objects (which took longer than generating them).
    closes = _insert_new(session, MarketObservationRecord, "observation_id", closes)
    quotes = _insert_new(session, MarketQuoteRecord, "quote_id", quotes)
    cutoff = now - timedelta(days=DEMO_QUOTE_KEEP_DAYS)
    removed = (
        session.query(MarketQuoteRecord)
        .filter(MarketQuoteRecord.source_system == SOURCE,
                MarketQuoteRecord.source_reference == "demo:market",
                MarketQuoteRecord.observed_at_utc < cutoff)
        .delete(synchronize_session=False)
    )
    return {"market_close_rows": len(closes), "market_quote_rows": len(quotes),
            "market_quotes_removed": removed}


# ---------------------------------------------------------------------------
# Top up the demo fixtures a newer build adds, on a volume an older build seeded
# ---------------------------------------------------------------------------


def demo_contract_notes(text: str, counterparty_id: str) -> str:
    """A demo contract's notes: its counterparty by name (as the contract editor records it)."""

    name = next(row[1] for row in COUNTERPARTIES if row[0] == counterparty_id)
    return json.dumps({"counterparty": name, "operator_notes": text}, sort_keys=True)


def _demo_contract_counterparties(session) -> int:
    """Name the counterparty on demo contracts an older volume holds without one.

    Only a demo contract whose notes are still the seed's own plain text (or empty) is
    changed; a contract a tester edited keeps what they wrote.
    """

    owners = {row[0]: row[9] for row in CONTRACTS}
    owners[CROSS_BORDER_CONTRACT] = CROSS_BORDER_COUNTERPARTY
    changed = 0
    for contract_id, counterparty_id in owners.items():
        row = session.get(UpstreamResourceContractRecord, contract_id)
        if row is None:
            continue
        notes = (row.notes or "").strip()
        if notes and not notes.startswith((CONTRACT_NOTE, LEGACY_CONTRACT_NOTE)):
            continue
        plain = CONTRACT_NOTE if not notes or notes.startswith(LEGACY_CONTRACT_NOTE) else notes
        row.notes = demo_contract_notes(plain, counterparty_id)
        changed += 1
    return changed


def _fixture_scopes():
    """The demo reference rows a fresh seed writes and an older volume may lack.

    Each is (model, filter on the demo rows): only rows matching the filter are copied, and
    only when their primary key is absent, so nothing a tester changed or a real source
    stored is touched. Contracts, trades and books are not topped up (a tester may have removed
    them on purpose), except one demo contract of each typed kind, which an older volume lacks.
    """

    from eurogas_nexus.db.models.decision import DecisionCaseRecord

    return (
        ("tariffs", TsoTariffRecord,
         lambda model: model.document_id == SIMULATED_TARIFF_DOCUMENT),
        ("review_case", DecisionCaseRecord,
         lambda model: model.case_id == DEMO_REVIEW_CASE_ID),
        ("credit_lines", CreditLineRecord,
         lambda model: model.counterparty_id.in_([row[0] for row in COUNTERPARTIES])),
        ("mandates", TraderMandateRecord,
         lambda model: model.mandate_id.like("DEMO-%")),
        ("routes", RouteCandidateRecord,
         lambda model: model.route_id.like("demo-%")),
        # One contract of each typed kind, added once to an older demo volume (the master
        # sorts before its confirmation, so it is inserted first).
        ("typed_contracts", UpstreamResourceContractRecord,
         lambda model: model.contract_id.in_(TYPED_DEMO_CONTRACTS)),
        # Approved hedge bands of the demo contracts (a band for a contract a tester removed
        # is not re-added: ``ensure_demo_fixtures`` keeps only contracts still stored).
        ("hedge_approvals", HedgeApprovalRecord,
         lambda model: model.contract_id.in_([row[0] for row in CONTRACTS]
                                             + [CROSS_BORDER_CONTRACT])),
    )


def ensure_demo_fixtures(session, now: datetime) -> dict[str, int]:
    """Add the demo reference rows a fresh seed would write and this store lacks; idempotent.

    A volume seeded by an older build kept its rows ("testers' changes kept") but never got
    what a newer seed adds: the simulated tariffs (so "TTF -> NBP net of transport"
    showed its inputs as missing), the case awaiting review, a new credit line, the approved
    hedge bands of demo contracts that still exist (a removed contract's band is not
    re-added), the firm storage at CEGH and the demo assumption set (storage costs). The fresh
    seed is written to a throwaway in-memory store with the same ``now`` and its demo rows
    of those tables are copied where the primary key is absent. Simulated tariffs a published
    row has replaced are retired again straight after. The all-tenor demo market is written
    by the roll-forward itself (``seed_demo_market`` from the start of the history).
    """

    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import Session as OrmSession

    from eurogas_nexus.db.base import Base

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    counts: dict[str, int] = {}
    with OrmSession(engine) as fresh:
        # No history: only the reference rows are wanted from it.
        seed(fresh, now, history_days=0)
        fresh.flush()
        for name, model, demo_rows in _fixture_scopes():
            key = inspect(model).primary_key[0]
            candidates = fresh.query(model).filter(demo_rows(model)).order_by(key).all()
            if not candidates:
                continue
            ids = [getattr(row, key.key) for row in candidates]
            stored = {value for (value,) in session.query(key).filter(key.in_(ids))}
            added = 0
            columns = [column.key for column in inspect(model).column_attrs]
            for row in candidates:
                if getattr(row, key.key) in stored:
                    continue
                if model is HedgeApprovalRecord and session.get(
                    UpstreamResourceContractRecord, row.contract_id
                ) is None:
                    continue  # the contract was removed: its band is not re-added
                session.add(model(**{column: getattr(row, column) for column in columns}))
                added += 1
            if added:
                counts[f"fixture_{name}"] = added
    engine.dispose()
    session.flush()
    named = _demo_contract_counterparties(session)
    if named:
        counts["contract_counterparties"] = named
        session.flush()
    for name, added in seed_demo_storage_and_assumptions(session, now).items():
        if added:
            counts[f"fixture_{name}"] = added
    for name, added in seed_demo_gas_day(session, now).items():
        if added:
            counts[f"fixture_{name}"] = added
    session.flush()
    for name, added in seed_demo_beach(session, now).items():
        if added:
            counts[f"fixture_{name}"] = added
    if counts.get("fixture_tariffs"):
        retire_simulated_tariffs(session)
    return counts


if __name__ == "__main__":
    raise SystemExit(main())
