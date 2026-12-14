"""The demo desk's LNG book, rolled with the clock: completed, in progress and upcoming.

The fictional desk (``seed_demo_desk.py``) used to hold cargoes, hedges and contract windows
fixed on the day it was first seeded, so a demo started ten days later showed cargoes "laden"
with an ETA a week ago, hedges in an expired month and nothing new ahead. This module keeps one
LNG book (``demo-lng-atlantic``, the "LNG Atlantic desk") whose content is a pure function of
the date, so on any day the demo is seeded or rolled forward it holds three groups relative to
"now":

* **completed** (the last :data:`COMPLETED_DAYS`, kept to :data:`KEEP_DAYS`): delivered
  cargoes with their ``cargo.changed`` history written at the instants each step happened,
  hedges retired when their contract stopped trading, the hedge decision taken on each cargo
  (a decided case, its valuation snapshot frozen at the decision instant);
* **in progress**: a cargo discharging and sending out now, the next one arriving within days
  on its slot, an open hedge decision;
* **upcoming** (the next :data:`KNOWN_DAYS`): cargoes with ETAs ahead, hedged, part-hedged or
  open, the open ones bought on a hub-index cargo contract (TTF of the month after arrival
  minus 0.10 EUR/MWh) and not yet sold forward in a contract that still trades.

The programme
-------------
Cargo ``n`` arrives about every :data:`SPACING_DAYS` days from :data:`EPOCH`; its vessel,
load port, voyage, size, terminal and hedge policy are drawn from ``random.Random`` seeded
with ``n`` (never the run's clock), so every start on every day agrees. Its size is the desk's
declared scale (``seed_demo_desk.DESK_SCALE``, set on :data:`SCALE` by the seed): a standard
carrier, or a small-scale one every few cargoes, sent out at the scale's slot rate.

A cargo written before the full-size scale (2026-12-14) was a 60 to 70 GWh small-scale cargo
sent out at 5.4 GWh/d (:func:`planned` with ``legacy``). The roll recognises such a stored
cargo as the programme's own and lets it finish at the size it was written with (its slot,
hedges and contract agree with it); every cargo written from then on is full size. A re-seed
removes the demo rows, so the book it rolls is full size throughout. Each cargo moves
through its milestones: known (``loading``, planned lifting) at ETA - 90 days, ``laden`` at
departure, ``discharging`` at ETA, ``delivered`` when its slot's send-out ends. The hedged
policies sell the plan's send-out forward month by month at ETA - 40 days; a hedge leg is
retired the day after its month's contract stops trading (``domain/lng/in_transit``
``last_trading_day``), so no open hedge sits in an expired contract and the plan then asks for
the rest to be sold day-ahead or balance-of-month as it is sent out.

Every step is written at the instant it happened (never "now" for something in the past),
through the product's own paths: cargoes and slots through ``lng_positions_import.
store_lng_rows`` (which publishes ``cargo.changed``), hedges as ``lng_cargo_hedges`` with a
``cargo.changed`` capture, the cargo contract with a ``contract.changed`` capture and the
CP-13 "book" input noted. A cargo that is delivered has its open role alerts withdrawn by the
product's own consumer reaction (``lng_cargo_alerts.react``).

Testers' changes
----------------
A row this module wrote carries its marks (source ``DEMO_Sim`` with reference
``demo:book-cargo``; hedges created by :data:`TRADER` with a ``demo-bk-fut-`` reference; the
case created by :data:`TRADER`). A cargo is advanced only while its stored fields are exactly
what the programme wrote at its ``updated_at_utc``: a file import or any edit changes them, and
the cargo, its hedges and its contract are then left alone (and never pruned). Hedges that
someone else recorded or retired on a cargo stop every hedge change on it. Other demo cargoes
(the D1 case's, the Operations cargo) are aged by the same rule on their own marks.

Everything is fictional and simulated; nothing here trades, nominates or books (AGENTS.md
rules 8 and 17). The caller (the seed) refuses to run where simulated sources are not allowed.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

BOOK_ID = "demo-lng-atlantic"
BOOK_NAME = "LNG Atlantic desk"
MANDATE_ID = "DEMO-LNG-1"
TRADER = "demo.lng.trader"
#: Who retires a hedge leg whose contract stopped trading (the expiry, not a person).
EXPIRY_ACTOR = "demo-book: contract expired"
#: Who retires an exchange-delivery leg once the cargo has delivered.
SETTLED_ACTOR = "demo-book: settled at delivery"
#: The reference suffix of the cover an expired futures leg leaves: delivery at the hub.
DELIVERY_SUFFIX = ":delivery"
SOURCE = "DEMO_Sim"
EXCHANGE = "DEMO_EXCHANGE"
REF_CARGO = "demo:book-cargo"
REF_SLOT = "demo:book-slot"
PREFIX = "demo-bk-"
#: Cargo 0 arrives on this gas day; cargo n about ``n * SPACING_DAYS`` later.
EPOCH = date(2026, 1, 3)
SPACING_DAYS = 10
#: A cargo enters the book (planned lifting) this many days before its ETA: the upcoming horizon.
KNOWN_DAYS = 90
#: The hedged policies sell forward this many days before the ETA.
HEDGE_DAYS = 40
#: A cargo whose send-out ended up to this many days ago is still written on a fresh seed.
COMPLETED_DAYS = 45
#: A completed cargo and its rows are removed this many days after its send-out ended.
KEEP_DAYS = 60
#: The desk's declared scale (``seed_demo_desk.DESK_SCALE``), set by the seed when it loads
#: this module: the programme's sizes and rates come from there and nowhere else.
SCALE: Any = None
#: The programme as it was written before the full-size scale (2026-12-14): a small-scale
#: cargo of 60 to 70 GWh sent out at 5.4 GWh/d, its volume stored at 6.6 MWh a m3. A cargo
#: stored at that size finishes at it.
LEGACY_SEND_OUT_GWH_D = 5.4
LEGACY_ENERGY_GWH = (60.0, 70.0)
LEGACY_MWH_PER_M3 = 6.6
#: The LNG desk's mandate before the full-size scale (net MWh a month).
LEGACY_MANDATE_MWH = 250_000.0
#: MMBtu per MWh, for the cargo contract's quantity.
MMBTU_PER_MWH = 3.412142
#: The hub-index cargo contract: the hub of the month after arrival, minus this (EUR/MWh).
INDEX_DISCOUNT = -0.10
STAGES = ("loading", "laden", "discharging", "delivered")
OPEN_STAGES = ("loading", "laden", "discharging")

# Fictional fleet of the fictional firm (Northwind Gas Trading); places are only places.
VESSELS = ("NWG Kittiwake", "NWG Fulmar", "NWG Gannet", "NWG Petrel", "NWG Shearwater",
           "NWG Skua", "NWG Tern")
LOAD_PORTS = (("Sabine Pass", 29.73, -93.87), ("Corpus Christi", 27.80, -97.40),
              ("Hammerfest", 70.67, 23.68), ("Bonny", 4.42, 7.15))
#: (name as the demo's terminal terms hold it, country, lat, lon, hub)
TERMINALS = (("Rotterdam terminal", "NL", 51.96, 4.04, "TTF"),
             ("Rotterdam terminal", "NL", 51.96, 4.04, "TTF"),
             ("Zeebrugge terminal", "BE", 51.33, 3.20, "ZTP"))
#: Hedge policy by cargo number: share of the plan's send-out sold forward (None: kept open).
POLICIES = (("hedged", 1.0), ("part-hedged", 0.5), ("hedged", 1.0), ("open", None))


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _day_start(day: date) -> datetime:
    from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date

    return gas_day_start_for_date(day)


@dataclass(frozen=True)
class PlannedCargo:
    """One cargo of the programme, everything about it fixed by its number."""

    number: int
    vessel: str
    load_port: str
    load_lat: float
    load_lon: float
    terminal: str
    country: str
    lat: float
    lon: float
    hub: str
    eta_day: date
    eta: datetime
    departed: datetime
    known_at: datetime
    hedge_at: datetime
    slot_start: datetime
    slot_end: datetime
    send_out_days: int
    energy_gwh: float
    policy: str
    share: float | None
    #: The LNG volume (m3) and the slot's send-out rate (GWh a gas day).
    volume_m3: float = 0.0
    send_out_gwh_d: float = LEGACY_SEND_OUT_GWH_D
    #: ``standard`` or ``small-scale`` carrier; ``legacy``: written before the full size.
    size_class: str = "standard"

    @property
    def tag(self) -> str:
        return f"{self.eta_day:%Y%m%d}"

    @property
    def cargo_id(self) -> str:
        return f"{PREFIX}cargo-{self.tag}"

    @property
    def slot_id(self) -> str:
        return f"{PREFIX}slot-{self.tag}"

    @property
    def contract_id(self) -> str:
        return f"{PREFIX}cn-{self.tag}"

    @property
    def case_id(self) -> str:
        return f"case-{PREFIX}{self.tag}"

    @property
    def decided_at(self) -> datetime:
        """When the hedge decision is taken: at the hedge, or (kept open) at departure."""

        return self.hedge_at if self.share is not None else self.departed

    @property
    def pricing_month(self) -> str:
        first = (self.eta_day.replace(day=28) + timedelta(days=4)).replace(day=1)
        return f"{first:%Y-%m}"


def _scale() -> Any:
    if SCALE is None:
        raise RuntimeError("demo_book is loaded by seed_demo_desk, which sets its SCALE")
    return SCALE


def planned(number: int, *, legacy: bool = False) -> PlannedCargo:
    """Cargo ``number`` of the programme (deterministic: seeded by the number alone).

    ``legacy``: the cargo as the programme wrote it before the full-size scale.
    """

    rng = random.Random(f"demo-book-{number}")
    eta_day = EPOCH + timedelta(days=number * SPACING_DAYS + rng.choice((-1, 0, 0, 1)))
    eta = _day_start(eta_day) + timedelta(hours=rng.randint(1, 14))
    voyage = rng.randint(11, 16)
    if legacy:
        energy = round(rng.uniform(*LEGACY_ENERGY_GWH), 1)
        volume = round(energy * 1_000 / LEGACY_MWH_PER_M3, -2)
        rate, size_class = LEGACY_SEND_OUT_GWH_D, "legacy"
    else:
        scale = _scale()
        small = number % scale.small_scale_every == scale.small_scale_every - 1
        low, high = scale.small_scale_cargo_m3 if small else scale.standard_cargo_m3
        # One draw, as the size always took, so the rest of the cargo is as it was.
        volume = round(rng.uniform(low, high), -2)
        energy = round(float(_m3_to_gwh(volume, scale.lng_mwh_per_m3)), 1)
        rate = scale.small_scale_send_out_gwh_d if small else scale.send_out_gwh_d
        size_class = "small-scale" if small else "standard"
    days = math.ceil(energy / rate)
    port, port_lat, port_lon = LOAD_PORTS[rng.randrange(len(LOAD_PORTS))]
    terminal, country, lat, lon, hub = TERMINALS[number % len(TERMINALS)]
    policy, share = POLICIES[number % len(POLICIES)]
    return PlannedCargo(
        number=number, vessel=VESSELS[number % len(VESSELS)], load_port=port,
        load_lat=port_lat, load_lon=port_lon, terminal=terminal, country=country, lat=lat,
        lon=lon, hub=hub, eta_day=eta_day, eta=eta, departed=eta - timedelta(days=voyage),
        known_at=_day_start(eta_day - timedelta(days=KNOWN_DAYS)) + timedelta(hours=9),
        hedge_at=_day_start(eta_day - timedelta(days=HEDGE_DAYS)) + timedelta(hours=9, minutes=30),
        slot_start=_day_start(eta_day), slot_end=_day_start(eta_day + timedelta(days=days)),
        send_out_days=days, energy_gwh=energy, policy=policy, share=share,
        volume_m3=volume, send_out_gwh_d=rate, size_class=size_class,
    )


def _m3_to_gwh(volume_m3: float, mwh_per_m3: float) -> Decimal:
    """The product's own conversion (``units.lng_m3_to_mwh``), in GWh."""

    from eurogas_nexus.domain.market.units import lng_m3_to_mwh

    return lng_m3_to_mwh(Decimal(str(volume_m3)), Decimal(str(mwh_per_m3))) / 1_000


def programme(today: date, *, back_days: int, ahead_days: int) -> list[PlannedCargo]:
    """The cargoes whose ETA falls from ``back_days`` before to ``ahead_days`` after today."""

    first = math.floor(((today - timedelta(days=back_days)) - EPOCH).days / SPACING_DAYS) - 1
    last = math.ceil(((today + timedelta(days=ahead_days)) - EPOCH).days / SPACING_DAYS) + 1
    lower, upper = today - timedelta(days=back_days), today + timedelta(days=ahead_days)
    return [cargo for cargo in (planned(n) for n in range(first, last + 1))
            if lower <= cargo.eta_day <= upper]


def stage_at(cargo: PlannedCargo, moment: datetime) -> str | None:
    """The cargo's status at ``moment`` (``None`` before it is known)."""

    if moment < cargo.known_at:
        return None
    if moment < cargo.departed:
        return "loading"
    if moment < cargo.eta:
        return "laden"
    if moment < cargo.slot_end:
        return "discharging"
    return "delivered"


def _milestone(cargo: PlannedCargo, stage: str) -> datetime:
    return {"loading": cargo.known_at, "laden": cargo.departed, "discharging": cargo.eta,
            "delivered": cargo.slot_end}[stage]


def cargo_row(cargo: PlannedCargo, stage: str, moment: datetime) -> dict[str, Any]:
    """The cargo as the programme writes it at ``moment`` in ``stage``."""

    return {
        "cargo_id": cargo.cargo_id, "vessel_name": cargo.vessel, "vessel_imo": None,
        "status": stage, "load_port": cargo.load_port, "load_country": None,
        "load_lat": cargo.load_lat, "load_lon": cargo.load_lon,
        "departed_at_utc": cargo.departed, "destination_terminal": cargo.terminal,
        "destination_country": cargo.country, "destination_lat": cargo.lat,
        "destination_lon": cargo.lon, "eta_utc": cargo.eta,
        "volume_m3": cargo.volume_m3,
        "energy_gwh": cargo.energy_gwh, "book_id": BOOK_ID, "source_system": SOURCE,
        "source_reference": REF_CARGO, "updated_at_utc": moment,
        "eta_basis": "master_notice", "eta_confidence": "high" if stage != "loading" else "low",
    }


#: The fields compared to decide whether a stored cargo is still the programme's.
_CHECKED = ("vessel_name", "status", "load_port", "destination_terminal", "energy_gwh",
            "book_id", "source_system", "source_reference")


def _untouched(row, cargo: PlannedCargo) -> bool:
    """True while the stored cargo is exactly what the programme wrote at its last write."""

    at = _aware(row.updated_at_utc)
    stage = stage_at(cargo, at) if at is not None else None
    if stage is None:
        return False
    expected = cargo_row(cargo, stage, at)
    if any(getattr(row, name) != expected[name] for name in _CHECKED):
        return False
    return (_aware(row.eta_utc) == cargo.eta
            and _aware(row.departed_at_utc) == cargo.departed)


def _programmed(row, cargo: PlannedCargo) -> PlannedCargo | None:
    """The programme's version of a stored cargo: as the programme writes it now, or as it
    wrote it before the full-size scale (it then finishes at that size); ``None`` when
    someone changed it."""

    if _untouched(row, cargo):
        return cargo
    legacy = planned(cargo.number, legacy=True)
    return legacy if _untouched(row, legacy) else None


def _slot_row(cargo: PlannedCargo, moment: datetime) -> dict[str, Any]:
    return {
        "slot_id": cargo.slot_id, "terminal_name": cargo.terminal,
        "terminal_country": cargo.country, "terminal_lat": cargo.lat, "terminal_lon": cargo.lon,
        "window_start_utc": cargo.slot_start, "window_end_utc": cargo.slot_end,
        "send_out_gwh_d": cargo.send_out_gwh_d, "energy_gwh": cargo.energy_gwh,
        "cargo_id": cargo.cargo_id, "book_id": BOOK_ID, "source_system": SOURCE,
        "source_reference": REF_SLOT, "updated_at_utc": moment,
    }


def _expiry_at(month: str) -> datetime:
    """The first instant a month's contract no longer trades: the day after its last."""

    from eurogas_nexus.domain.lng.in_transit import last_trading_day

    return datetime.combine(last_trading_day(month) + timedelta(days=1),
                            datetime.min.time(), tzinfo=UTC) + timedelta(hours=6)


# --------------------------------------------------------------------------------- the roll


def roll_book(session, now: datetime, seed) -> dict[str, int]:
    """Bring the demo LNG book to ``now``: idempotent, deterministic, testers' rows kept.

    ``seed`` is the seed module (its curve shape names the simulated trade prices). Returns
    counts of what was written. A store that was never seeded is left alone.
    """

    from eurogas_nexus.db.models import TradingBookRecord

    now = _aware(now)
    counts: dict[str, int] = {}
    if session.get(TradingBookRecord, "demo-nl-ttf") is None:
        return counts
    _ensure_book(session, now, counts)
    today = now.date()
    cargoes = programme(today, back_days=COMPLETED_DAYS + 20, ahead_days=KNOWN_DAYS + 2)
    changed_contracts: list[str] = []
    for cargo in cargoes:
        if stage_at(cargo, now) is None:
            continue
        _roll_cargo(session, cargo, now, seed, counts, changed_contracts)
    _age_other_demo_cargoes(session, now, counts)
    counts["book_pruned"] = _prune(session, now)
    if changed_contracts:
        from eurogas_nexus.application.market_event_capture import capture_desk
        from eurogas_nexus.application.opportunities.schedule import note_input_changed

        note_input_changed(session, "book", reason="demo book roll", at_utc=now)
        capture_desk(session, contract_ids=changed_contracts, now_utc=now)
    session.flush()
    return {key: value for key, value in counts.items() if value}


def _bump(counts: dict[str, int], key: str, by: int = 1) -> None:
    counts[key] = counts.get(key, 0) + by


def _ensure_book(session, now: datetime, counts: dict[str, int]) -> None:
    """The LNG book and its mandate, added once (a tester's change to either is kept)."""

    from eurogas_nexus.db.models import TraderMandateRecord, TradingBookRecord

    if session.get(TradingBookRecord, BOOK_ID) is None:
        session.add(TradingBookRecord(
            book_id=BOOK_ID, name=BOOK_NAME, legal_entity="NWG-NL", region="europe",
            business="LNG", base_currency="EUR", active=True, updated_by="demo-seed",
            updated_at_utc=now,
        ))
        _bump(counts, "book_books")
    # A month's programme and one more standard cargo (the desk's declared scale).
    room = _scale().lng_mandate_mwh_per_month
    mandate = session.get(TraderMandateRecord, MANDATE_ID)
    if mandate is None:
        session.add(TraderMandateRecord(
            mandate_id=MANDATE_ID, trader=TRADER, display_name="LNG desk trader",
            book_ids=[BOOK_ID], hubs=["TTF", "ZTP"],
            max_net_mwh_per_month=room, max_tenor_months=6, physical_allowed=True,
            financial_allowed=True, valid_until=date(now.year + 1, 9, 30),
            updated_by="demo-seed", updated_at_utc=now,
        ))
        _bump(counts, "book_mandates")
    elif (mandate.updated_by == "demo-seed"
          and float(mandate.max_net_mwh_per_month or 0) == LEGACY_MANDATE_MWH):
        # The seed's own mandate at the size before full-size cargoes: now the declared one
        # (a tester's change to it is kept).
        mandate.max_net_mwh_per_month = room
        mandate.updated_at_utc = now
        _bump(counts, "book_mandates")
    session.flush()


def _store_cargo(session, cargo: PlannedCargo, stage: str, moment: datetime,
                 *, with_slot: bool) -> None:
    from eurogas_nexus.application.lng_positions_import import store_lng_rows

    if with_slot:
        store_lng_rows(session, "slot", [_slot_row(cargo, moment)], now_utc=moment)
    store_lng_rows(session, "cargo", [cargo_row(cargo, stage, moment)], now_utc=moment)


def _roll_cargo(session, cargo: PlannedCargo, now: datetime, seed, counts: dict[str, int],
                changed_contracts: list[str]) -> None:
    from eurogas_nexus.db.models import LngCargoRecord

    row = session.get(LngCargoRecord, cargo.cargo_id)
    target = stage_at(cargo, now)
    if row is None:
        if cargo.slot_end < now - timedelta(days=COMPLETED_DAYS):
            return  # older than the completed window: not written on a fresh seed
        current = None
    elif (version := _programmed(row, cargo)) is None:
        _bump(counts, "book_kept_edited")
        return
    else:
        cargo, current = version, row.status
    # Every step still to apply, at the instant it happened, in time order.
    steps: list[tuple[datetime, str, Any]] = []
    done = -1 if current is None else STAGES.index(current)
    for index, stage in enumerate(STAGES):
        if done < index <= STAGES.index(target):
            steps.append((_milestone(cargo, stage), "stage", stage))
    hedges_ours, held = _hedges_state(session, cargo.cargo_id)
    if cargo.share is not None and hedges_ours and not held and cargo.hedge_at <= now:
        steps.append((cargo.hedge_at, "hedge", None))
    if hedges_ours:
        months = {leg.delivery_month for leg in held
                  if leg.retired_at_utc is None and not _is_delivery(leg)}
        months |= _planned_months(cargo) if not held and cargo.share is not None else set()
        for month in sorted(months):
            expiry = _expiry_at(month)
            if expiry <= now:
                steps.append((expiry, "expire", month))
    _case_steps(session, cargo, now, steps)
    order = {"stage": 0, "case_open": 1, "hedge": 2, "case_decide": 3, "expire": 4}
    for moment, kind, value in sorted(steps, key=lambda item: (item[0], order[item[1]])):
        if kind == "stage":
            if value == "delivered" and hedges_ours:
                # Settled with the delivery: one revision says both.
                _bump(counts, "book_hedges_settled", _settle(session, cargo.cargo_id, moment))
            _store_cargo(session, cargo, value, moment, with_slot=value == "loading")
            _bump(counts, f"book_cargo_{value}")
            if value == "loading" and cargo.share is None:
                if _write_contract(session, cargo, moment, seed):
                    changed_contracts.append(cargo.contract_id)
                    _bump(counts, "book_contracts")
            if value == "delivered":
                _withdraw_alerts(session, cargo.cargo_id, moment)
        elif kind == "hedge":
            _bump(counts, "book_hedge_legs", _place_hedges(session, cargo, moment, seed))
        elif kind == "expire":
            delivering = stage_at(cargo, moment) != "delivered"
            _bump(counts, "book_hedges_expired",
                  _expire(session, cargo.cargo_id, value, moment, delivering=delivering))
        elif kind == "case_open":
            _bump(counts, "book_cases", _open_case(session, cargo, moment))
        elif kind == "case_decide":
            _bump(counts, "book_decisions", _decide_case(session, cargo, moment))
    session.flush()


def _planned_months(cargo: PlannedCargo) -> set[str]:
    """The months the cargo's send-out falls in (where its hedges, once placed, sit)."""

    days = (_aware(cargo.slot_end) - _aware(cargo.slot_start)).days
    return {f"{cargo.eta_day + timedelta(days=offset):%Y-%m}" for offset in range(days)}


def _hedges_state(session, cargo_id: str) -> tuple[bool, list]:
    """(the hedges on the cargo are all the programme's, every leg ever held on it)."""

    from eurogas_nexus.db.models import LngCargoHedgeRecord

    legs = (session.query(LngCargoHedgeRecord)
            .filter(LngCargoHedgeRecord.cargo_id == cargo_id).all())
    ours = all(
        leg.created_by == TRADER and (leg.reference or "").startswith(f"{PREFIX}fut-")
        and leg.retired_by in (None, EXPIRY_ACTOR, SETTLED_ACTOR)
        for leg in legs
    )
    return ours, legs


def _place_hedges(session, cargo: PlannedCargo, moment: datetime, seed) -> int:
    """Sell the plan's send-out forward, month by month, in contracts still trading."""

    from eurogas_nexus.application.lng_in_transit import CargoPlanError, send_out_plan
    from eurogas_nexus.application.market_event_capture import capture_desk
    from eurogas_nexus.db.models import LngCargoHedgeRecord, ScreenOrderObservationRecord

    try:
        plan, _slot = send_out_plan(session, cargo.cargo_id, now=moment)
    except CargoPlanError:
        return 0
    written = 0
    for cover in plan.months:
        if not cover.trading or cover.physical_mwh <= 0:
            continue
        mwh = round(cover.physical_mwh * float(cargo.share))
        if mwh <= 0:
            continue
        year, month = (int(part) for part in cover.month.split("-"))
        first = date(year, month, 1)
        order_id = f"{PREFIX}fut-{cargo.tag}-{cover.hub}-{cover.month}"
        months_ahead = max((year - moment.year) * 12 + month - moment.month, 0)
        hub = cover.hub if cover.hub in seed._CURVE_SHAPE else "TTF"
        price = seed._forward_curve_price(hub, first, months_ahead)  # simulated, invented
        if session.get(ScreenOrderObservationRecord, order_id) is None:
            session.add(ScreenOrderObservationRecord(
                order_observation_id=order_id, provider_id=EXCHANGE, venue="Exchange",
                account_label=TRADER, external_order_id=order_id, side="SELL",
                order_type="LIMIT", hub=cover.hub, product="Month",
                contract_code=f"{cover.hub}-M", delivery_start_utc=_day_start(first),
                delivery_end_utc=_day_start(seed._month_start(first, 1)),
                price=round(price, 2), currency="EUR", unit="EUR/MWh",
                quantity_mwh=float(mwh), filled_quantity_mwh=float(mwh),
                remaining_quantity_mwh=0, status="FILLED", observed_at_utc=moment,
                source_system=EXCHANGE, source_reference="demo:book-hedge",
                linked_strategy_id=None, linked_resource_id=cargo.cargo_id,
                research_only=True, human_review_required=True, book_id=BOOK_ID,
            ))
        session.add(LngCargoHedgeRecord(
            link_id=f"{PREFIX}h-{cargo.tag}-{cover.hub}-{cover.month}", cargo_id=cargo.cargo_id,
            hub=cover.hub, delivery_month=cover.month, mwh=Decimal(-mwh), reference=order_id,
            created_at_utc=moment, created_by=TRADER,
        ))
        written += 1
    session.flush()
    capture_desk(session, cargo_ids=[cargo.cargo_id], now_utc=moment)
    return written


def _is_delivery(leg) -> bool:
    return (leg.reference or "").endswith(DELIVERY_SUFFIX)


def _expire(session, cargo_id: str, month: str, moment: datetime, *, delivering: bool) -> int:
    """Retire the cargo's futures legs in ``month``: the contract stopped trading.

    The short futures go to delivery at the hub against the cargo's send-out that month, so
    while the cargo still has that send-out ahead the cover is kept as an exchange-delivery
    leg (reference ``<trade>:delivery``), settled when the cargo is delivered. No futures leg
    stays open in a contract that no longer trades.
    """

    from eurogas_nexus.application.market_event_capture import capture_desk
    from eurogas_nexus.db.models import LngCargoHedgeRecord

    legs = (session.query(LngCargoHedgeRecord)
            .filter(LngCargoHedgeRecord.cargo_id == cargo_id,
                    LngCargoHedgeRecord.delivery_month == month,
                    LngCargoHedgeRecord.retired_at_utc.is_(None)).all())
    legs = [leg for leg in legs if not _is_delivery(leg)]
    for leg in legs:
        leg.retired_at_utc = moment
        leg.retired_by = EXPIRY_ACTOR
        if delivering:
            session.add(LngCargoHedgeRecord(
                link_id=f"{leg.link_id}-dlv", cargo_id=cargo_id, hub=leg.hub,
                delivery_month=month, mwh=leg.mwh,
                reference=f"{leg.reference}{DELIVERY_SUFFIX}", created_at_utc=moment,
                created_by=TRADER,
            ))
    if legs:
        session.flush()
        capture_desk(session, cargo_ids=[cargo_id], now_utc=moment)
    return len(legs)


def _settle(session, cargo_id: str, moment: datetime) -> int:
    """At delivery every leg still open on the cargo (its exchange deliveries) is settled."""

    from eurogas_nexus.db.models import LngCargoHedgeRecord

    legs = (session.query(LngCargoHedgeRecord)
            .filter(LngCargoHedgeRecord.cargo_id == cargo_id,
                    LngCargoHedgeRecord.retired_at_utc.is_(None)).all())
    for leg in legs:
        leg.retired_at_utc = moment
        leg.retired_by = SETTLED_ACTOR
    session.flush()
    return len(legs)


def _withdraw_alerts(session, cargo_id: str, moment: datetime) -> None:
    """A delivered cargo's open role alerts are withdrawn by the product's own reaction."""

    from eurogas_nexus.application import lng_cargo_alerts
    from eurogas_nexus.db.models import MarketEventRecord

    if not lng_cargo_alerts._open_alerts(session, cargo_id):
        return
    record = (session.query(MarketEventRecord)
              .filter(MarketEventRecord.subject_key == f"cargo:{cargo_id}",
                      MarketEventRecord.event_type == "cargo.changed")
              .order_by(MarketEventRecord.revision.desc()).first())
    if record is not None:
        lng_cargo_alerts.react(session, record, now=moment)


# ------------------------------------------------------------------------------ contracts


def _write_contract(session, cargo: PlannedCargo, moment: datetime, seed) -> bool:
    """The open cargo's DES purchase: the hub of the month after arrival minus 0.10."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import examples, kinds

    if session.get(UpstreamResourceContractRecord, cargo.contract_id) is not None:
        return False
    terms = kinds.parse_terms("LNG_CARGO", {
        **examples.cargo_terms(cargo.eta_day),
        "cargo_reference": f"NWG-{cargo.tag}", "delivery_term": "DES",
        "load_port": cargo.load_port, "discharge_terminal": cargo.terminal,
        "terminal_hub": cargo.hub,
        "window_start": (cargo.eta_day - timedelta(days=2)).isoformat(),
        "window_end": (cargo.eta_day + timedelta(days=2)).isoformat(),
        "quantity_mmbtu": round(cargo.energy_gwh * 1_000 * MMBTU_PER_MWH, -3),
        "price_formula": "hub", "hub_index": "TTF", "slope": 1.0,
        "constant": INDEX_DISCOUNT, "price_unit": "EUR/MWh",
        "pricing_month": cargo.pricing_month, "vessel_name": cargo.vessel,
        "lng_cargo_id": cargo.cargo_id,
    })
    base = kinds.derive_base_fields("LNG_CARGO", terms)
    fields = base.pop("notes_fields")
    notes = {**{k: v for k, v in fields.items() if v is not None}, "demo": True}
    variable = base.pop("variable_cost_gbp_mwh", None)
    if variable is not None:
        notes["variable_cost_gbp_mwh"] = variable
    session.add(UpstreamResourceContractRecord(
        contract_id=cargo.contract_id,
        contract_name=f"{cargo.vessel} cargo, TTF {cargo.pricing_month} minus 0.10",
        **base, tolerance_risk_allowance_gbp_mwh=None, owned_entry_capacity_mwh_per_day=None,
        owned_exit_capacity_mwh_per_day=None, notes=json.dumps(notes, sort_keys=True),
        book_id=BOOK_ID, contract_kind="LNG_CARGO", contract_kind_reviewed=True,
        kind_terms=kinds.canonical_terms(terms),
        unmodelled_terms=f"Fictional DES cargo, priced on the hub index. {seed.CONTRACT_NOTE}",
        master_contract_id=None, created_at_utc=moment, updated_at_utc=moment,
    ))
    session.flush()
    return True


# -------------------------------------------------------------------------- decision cases


def _case_steps(session, cargo: PlannedCargo, now: datetime, steps: list) -> None:
    """The cargo's hedge decision: opened two hours before it is taken, decided then."""

    from eurogas_nexus.db.models.decision import DecisionCaseRecord

    opened = cargo.hedge_at - timedelta(hours=2)
    row = session.get(DecisionCaseRecord, cargo.case_id)
    if row is None and opened <= now and cargo.slot_end > now - timedelta(days=KEEP_DAYS):
        steps.append((opened, "case_open", None))
        if cargo.decided_at <= now:
            steps.append((cargo.decided_at, "case_decide", None))
    elif (row is not None and row.status == "OPEN" and row.created_by == TRADER
          and _aware(row.updated_at_utc) == opened and cargo.decided_at <= now):
        steps.append((cargo.decided_at, "case_decide", None))


def _open_case(session, cargo: PlannedCargo, moment: datetime) -> int:
    from eurogas_nexus.db.models.decision import DecisionCaseRecord
    from eurogas_nexus.db.repositories.audit import record_audit_event

    if session.get(DecisionCaseRecord, cargo.case_id) is not None:
        return 0
    month = f"{cargo.eta_day:%Y-%m}"
    kept = cargo.share is None
    session.add(DecisionCaseRecord(
        case_id=cargo.case_id,
        objective=(f"{cargo.vessel} arrives at the {cargo.terminal} on "
                   f"{cargo.eta_day:%d %b %Y} (about {cargo.energy_gwh:,.0f} GWh): sell its "
                   f"send-out forward in {cargo.hub} {month}, or keep it open"
                   + (" against its TTF-indexed purchase?" if kept else "?")),
        status="OPEN", created_by=TRADER, created_at_utc=moment, updated_at_utc=moment,
        gas_day=cargo.eta_day.isoformat(), delivery_product="Month", hub_id=cargo.hub,
        portfolio_ref=BOOK_ID, snapshot_id="",
        decision_due_at_utc=cargo.decided_at,
        assumptions_json=[{"key": "cargo_energy_gwh", "value": f"{cargo.energy_gwh}",
                           "source": "MANUAL", "note": "The cargo's energy (simulated)."}],
        alternatives_json=[
            {"alternative_id": "sell-forward", "label": f"Sell {cargo.hub} {month} forward",
             "description": "At the simulated month price.", "economics_ref": "",
             "warnings": ["simulated price"]},
            {"alternative_id": "keep-open", "label": "Keep open, sell as it is sent out",
             "description": "Day-ahead or balance-of-month as it sends out.",
             "economics_ref": "", "warnings": []},
        ],
        evidence_json=[], ai_findings_json=[],
        warnings_json=["Every figure behind it is simulated."],
    ))
    record_audit_event(
        session, event_type="decision.case", principal=TRADER, action="decision_case_create",
        resource=f"decision_case:{cargo.case_id}", outcome="created", severity="info",
        detail=f"demo book; gas_day={cargo.eta_day.isoformat()}", source_system="decision",
        now_utc=moment,
    )
    session.flush()
    return 1


def _front_month(moment: datetime) -> str:
    first = (moment.date().replace(day=28) + timedelta(days=4)).replace(day=1)
    return f"{first:%Y-%m}"


def _decide_case(session, cargo: PlannedCargo, moment: datetime) -> int:
    """Decide the case at ``moment``, its prices frozen as they were known then."""

    from eurogas_nexus.application.caller import firm_caller
    from eurogas_nexus.application.valuation_snapshot import (
        freeze_snapshot,
        open_valuation_snapshot,
    )
    from eurogas_nexus.db.models.decision import DecisionCaseDecisionRecord, DecisionCaseRecord
    from eurogas_nexus.db.repositories.audit import record_audit_event
    from eurogas_nexus.domain.valuation.periods import DeliveryPeriod

    row = session.get(DecisionCaseRecord, cargo.case_id)
    if row is None or row.status != "OPEN":
        return 0
    reader = open_valuation_snapshot(session, caller=firm_caller(session=session),
                                     as_of_utc=moment, book_id=BOOK_ID, demo_desk=True)
    # The cargo's own months (a month further out than the front one may have had no price
    # held then, and the snapshot says so) and the front month the desk was quoting.
    for month in sorted(_planned_months(cargo) | {_front_month(moment)}):
        year, number = (int(part) for part in month.split("-"))
        reader.price(cargo.hub, DeliveryPeriod.month(year, number))
    manifest = freeze_snapshot(session, reader, purpose="decision_case", created_by=TRADER)
    snapshot_id = manifest.snapshot_id
    kept = cargo.share is None
    note = ("Kept open: bought on TTF of the month after arrival, sold as it is sent out."
            if kept else f"Sold {cargo.policy}: {int((cargo.share or 0) * 100)} % of the "
            "send-out forward, month by month.")
    session.add(DecisionCaseDecisionRecord(
        record_id=f"drec-{PREFIX}{cargo.tag}", case_id=cargo.case_id, outcome="accepted",
        actor=TRADER, note=note, evidence_refs_json=[f"valuation_snapshot:{snapshot_id}"],
        recorded_at_utc=moment,
    ))
    row.evidence_json = [{"kind": "PORTFOLIO_SNAPSHOT", "ref": f"valuation_snapshot:{snapshot_id}",
                          "label": "Prices as known at the decision (simulated)",
                          "as_of_utc": moment.isoformat(), "snapshot_id": snapshot_id}]
    row.snapshot_id = snapshot_id
    row.status = "DECIDED"
    row.updated_at_utc = moment
    record_audit_event(
        session, event_type="decision.case", principal=TRADER, action="decision_case_record",
        resource=f"decision_case:{cargo.case_id}", outcome="accepted", severity="info",
        detail="demo book; evidence=1", source_system="decision", now_utc=moment,
    )
    session.flush()
    return 1


# ------------------------------------------------------------------ the other demo cargoes


#: Demo cargoes written elsewhere in the seed, aged by the same clock: (source, reference).
OTHER_DEMO_CARGOES = (("DEMO_Sim", "demo:d1-cargo"), ("DEMO_Sim", "demo:operations-cargo"))


def _age_other_demo_cargoes(session, now: datetime, counts: dict[str, int]) -> None:
    """Laden past its ETA -> discharging; discharging past its slot's end -> delivered.

    Only a cargo that still carries the seed's own source and reference and whose hedges (if
    any) no one recorded: a tester's import or hedge stops it. Each step is written at the
    instant it happened (the ETA, the slot's end) and published as ``cargo.changed``.
    """

    from sqlalchemy import or_

    from eurogas_nexus.db.models import LngCargoHedgeRecord, LngCargoRecord, RegasSlotRecord

    rows = (session.query(LngCargoRecord)
            .filter(or_(*[(LngCargoRecord.source_system == source)
                          & (LngCargoRecord.source_reference == reference)
                          for source, reference in OTHER_DEMO_CARGOES]),
                    LngCargoRecord.status.in_(("laden", "discharging")))
            .order_by(LngCargoRecord.cargo_id).all())
    for row in rows:
        if session.query(LngCargoHedgeRecord).filter(
                LngCargoHedgeRecord.cargo_id == row.cargo_id).first() is not None:
            _bump(counts, "book_kept_edited")
            continue
        slot = (session.query(RegasSlotRecord).filter(RegasSlotRecord.cargo_id == row.cargo_id)
                .order_by(RegasSlotRecord.window_start_utc).first())
        eta = _aware(row.eta_utc)
        end = _aware(slot.window_end_utc) if slot is not None else (
            None if eta is None else eta + timedelta(days=2))
        steps = []
        if row.status == "laden" and eta is not None and eta <= now:
            steps.append(("discharging", max(eta, _aware(row.updated_at_utc))))
        if end is not None and end <= now and (steps or row.status == "discharging"):
            steps.append(("delivered", max(end, _aware(row.updated_at_utc))))
        for status, moment in steps:
            _restate(session, row, status, moment)
            _bump(counts, f"demo_cargo_{status}")
            if status == "delivered":
                _withdraw_alerts(session, row.cargo_id, moment)


def _restate(session, row, status: str, moment: datetime) -> None:
    from eurogas_nexus.application.lng_positions_import import store_lng_rows

    store_lng_rows(session, "cargo", [{
        "cargo_id": row.cargo_id, "status": status, "updated_at_utc": moment,
    }], now_utc=moment)


# ------------------------------------------------------------------------------- pruning


def _prune(session, now: datetime) -> int:
    """Remove programme cargoes whose send-out ended more than :data:`KEEP_DAYS` ago, with
    their slot, hedges, trades, contract and decision case; an edited one is kept."""

    from eurogas_nexus.db.models import (
        LngCargoHedgeRecord,
        LngCargoRecord,
        RegasSlotRecord,
        ScreenOrderObservationRecord,
        UpstreamResourceContractRecord,
    )
    from eurogas_nexus.db.models.decision import DecisionCaseDecisionRecord, DecisionCaseRecord

    removed = 0
    cutoff = now - timedelta(days=KEEP_DAYS)
    rows = (session.query(LngCargoRecord)
            .filter(LngCargoRecord.cargo_id.like(f"{PREFIX}cargo-%"),
                    LngCargoRecord.status == "delivered").all())
    for row in rows:
        try:
            cargo = _cargo_of(row.cargo_id)
        except ValueError:
            continue
        cargo = None if cargo is None else _programmed(row, cargo)
        if cargo is None or cargo.slot_end >= cutoff:
            continue
        ours, _legs = _hedges_state(session, row.cargo_id)
        if not ours:
            continue
        session.query(LngCargoHedgeRecord).filter(
            LngCargoHedgeRecord.cargo_id == row.cargo_id).delete(synchronize_session=False)
        session.query(ScreenOrderObservationRecord).filter(
            ScreenOrderObservationRecord.order_observation_id.like(f"{PREFIX}fut-{cargo.tag}-%")
        ).delete(synchronize_session=False)
        session.query(RegasSlotRecord).filter(
            RegasSlotRecord.slot_id == cargo.slot_id).delete(synchronize_session=False)
        contract = session.get(UpstreamResourceContractRecord, cargo.contract_id)
        if contract is not None and _aware(contract.updated_at_utc) == _aware(
                contract.created_at_utc):
            session.delete(contract)
        case = session.get(DecisionCaseRecord, cargo.case_id)
        if case is not None and case.created_by == TRADER and case.status == "DECIDED":
            session.query(DecisionCaseDecisionRecord).filter(
                DecisionCaseDecisionRecord.case_id == cargo.case_id
            ).delete(synchronize_session=False)
            session.delete(case)
        session.delete(row)
        removed += 1
    session.flush()
    return removed


def clear_book(session) -> None:
    """Remove every programme row (a re-seed writes the book again from its date)."""

    from eurogas_nexus.db.models import (
        LngCargoHedgeRecord,
        LngCargoRecord,
        RegasSlotRecord,
        UpstreamResourceContractRecord,
    )
    from eurogas_nexus.db.models.decision import DecisionCaseDecisionRecord, DecisionCaseRecord

    pattern = f"{PREFIX}%"
    session.query(LngCargoHedgeRecord).filter(
        LngCargoHedgeRecord.cargo_id.like(pattern)).delete(synchronize_session=False)
    session.query(RegasSlotRecord).filter(
        RegasSlotRecord.slot_id.like(pattern)).delete(synchronize_session=False)
    session.query(LngCargoRecord).filter(
        LngCargoRecord.cargo_id.like(pattern)).delete(synchronize_session=False)
    session.query(UpstreamResourceContractRecord).filter(
        UpstreamResourceContractRecord.contract_id.like(pattern)).delete(synchronize_session=False)
    cases = f"case-{PREFIX}%"
    session.query(DecisionCaseDecisionRecord).filter(
        DecisionCaseDecisionRecord.case_id.like(cases)).delete(synchronize_session=False)
    session.query(DecisionCaseRecord).filter(
        DecisionCaseRecord.case_id.like(cases)).delete(synchronize_session=False)


def _cargo_of(cargo_id: str) -> PlannedCargo | None:
    """The programme cargo an id names (its ETA gas day is in the id)."""

    day = datetime.strptime(cargo_id.rsplit("-", 1)[-1], "%Y%m%d").date()
    for cargo in programme(day, back_days=2, ahead_days=2):
        if cargo.cargo_id == cargo_id:
            return cargo
    return None
