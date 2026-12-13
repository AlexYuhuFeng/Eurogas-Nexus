"""Beach delivery for the desk: the records of each gas day, and the reads built on them.

A beach contract is a row of ``upstream_resource_contracts`` of kind ``BEACH_SUPPLY``
(``domain/beach/terms.py``), created and edited through the governed contract write like any
other kind, so its book, position, revisions and audit are the contract library's. This module
adds what the desk records about each gas day and reads back:

- the seller's **nomination received** and the **allocation**: ``beach_daily_quantities``
  (revisions, in the contract's unit); the newest of each is mirrored to
  ``contract_daily_deliveries`` (MWh), which "My gas day" and delivery performance read;
- **entry capacity booked** per stage and its confirmation: ``capacity_bookings``;
- the **instruction to the scheduling agent**: ``gas_day_nomination_events`` (``to_send`` =
  prepared, ``sent`` = marked as sent by a person, ``confirmed`` = what the agent confirmed).
  The product records the instruction; it never sends it;
- **benchmark values**: ``beach_benchmark_values``, typed by hand or imported from the
  customer's own exported file. A licensed assessment enters only this way. Where none is
  entered for the period and the series is public, the value is formed from public prices the
  product holds under the firm's consent, as the series' methodology in force says
  (``application/benchmark_methodology``).

Every write is audited (``db/repositories/audit``); the routes check the permission first
(``gas_day.record`` for the daily records, ``portfolio.write`` for benchmark values) and the
ORM applies book isolation to every read and write. Nothing here sends a nomination, an
instruction, a bid or an order to anyone (AGENTS.md rule 8).

The calculations are ``domain/beach`` (pure, exact); this module reads the records, states
each input's source, whether it was typed by hand, its as-of and whether it is simulated.

海滩交付应用层：记录每个气日的卖方提名、容量预订、调度代理指示与分配，并据此提供只读计算；
所有写入均有审计与权限检查，本产品从不发送任何提名或指示。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import tomllib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from eurogas_nexus.domain.beach import balance as beach_balance
from eurogas_nexus.domain.beach.capacity import (
    ExpectedFlow,
    Holding,
    capacity_position,
    public,
)
from eurogas_nexus.domain.beach.cost import (
    Input,
    benchmark_period,
    daily_cost,
    fx_exposure,
    strip,
)
from eurogas_nexus.domain.beach.nominations import deadlines as instruction_deadlines
from eurogas_nexus.domain.beach.nominations import timing as instruction_timing
from eurogas_nexus.domain.beach.pass_back import CashOut, DayRecords, statement
from eurogas_nexus.domain.beach.performance import PerformanceDay, period_result
from eurogas_nexus.domain.beach.quantities import (
    BeachUnitError,
    from_mwh,
    gas_day_hours,
    price_in_mwh,
    to_mwh,
)
from eurogas_nexus.domain.beach.terms import BeachSupplyTerms
from eurogas_nexus.domain.contracts import kinds

TEMPLATE_PREFIX = "beach_contract_"
#: The words every instruction carries: the desk's scheduling agent, never a company name.
AGENT = "scheduling agent"
#: Instruction statuses as the desk says them, and the gas-day checklist's own words.
INSTRUCTION_STATUS = {"prepared": "to_send", "sent": "sent", "confirmed": "confirmed"}
_STATUS_WORDS = {value: key for key, value in INSTRUCTION_STATUS.items()}
#: The most days one read covers.
MAX_DAYS = 92
MAX_IMPORT_ROWS = 5000
_SOURCE_HAND = "entered by hand"
_SOURCE_SIMULATED = "simulated"
_MWH = Decimal("0.001")


class BeachError(Exception):
    """A request the beach records refuse: ``code`` is stable, ``detail`` says why."""

    def __init__(self, code: str, detail: str, status: int = 422,
                 rows: list[dict[str, Any]] | None = None) -> None:
        self.code = code
        self.detail = detail
        self.status = status
        self.rows = rows
        super().__init__(f"{code}: {detail}")

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.detail}
        if self.rows:
            out["rows"] = self.rows
        return out


# --------------------------------------------------------------------------- templates


def _folders(environ: Mapping[str, str] | None) -> list[Path]:
    from eurogas_nexus.domain.deals.formats import DESK_DIR, format_dirs

    return [DESK_DIR, *format_dirs(dict(environ) if environ is not None else None)[1:]]


#: Dates a template's terms are checked with (a template states no period of its own).
_CHECK_PERIOD = {"period_start": "2000-10-01", "period_end": "2001-09-30"}


def templates(environ: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """The desk's beach contract templates: key, name, description, file and terms.

    A template is a starting point the desk edits (``reference_data/desk/beach_contract_*.toml``,
    overridden by a file of the same name in the desk folder). It states no period and no
    counterparty id; a contract started from it states its own. A template the terms model
    refuses is listed with its error instead of its terms.
    """

    found: dict[str, Path] = {}
    for folder in _folders(environ):
        if folder.is_dir():
            for path in sorted(folder.glob(f"{TEMPLATE_PREFIX}*.toml")):
                found[path.stem[len(TEMPLATE_PREFIX):]] = path
    out = []
    for key, path in sorted(found.items()):
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            terms = {"schema": "beach-supply/v1", **data["terms"],
                     "template": {"key": key.replace("_", "-")[:32], "version": 1}}
            BeachSupplyTerms.model_validate({**terms, **_CHECK_PERIOD})
        except (tomllib.TOMLDecodeError, KeyError, ValueError) as exc:
            out.append({"key": key, "file": path.name, "error": str(exc).splitlines()[0]})
            continue
        out.append({
            "key": key,
            "file": path.name,
            "name": data.get("name", key),
            "description": data.get("description", ""),
            "terms": terms,
            "to_state": ["period_start", "period_end", "counterparty_id"],
        })
    return out


# --------------------------------------------------------------------------- contracts


@dataclass(frozen=True)
class BeachContract:
    row: Any
    terms: BeachSupplyTerms

    @property
    def contract_id(self) -> str:
        return self.row.contract_id


def _actor(principal: Any) -> str:
    return str(getattr(principal, "name", None) or getattr(principal, "principal_id", None)
               or "api")


def contracts(session) -> list[BeachContract]:
    """The active beach contracts the caller's books hold (the ORM applies book scope)."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord as C

    rows = (
        session.query(C)
        .filter(C.contract_kind == kinds.BEACH_SUPPLY)
        .filter(C.retired_at_utc.is_(None))
        .order_by(C.contract_id)
        .all()
    )
    out = []
    for row in rows:
        terms = kinds.terms_of(row.contract_kind, row.kind_terms)
        if isinstance(terms, BeachSupplyTerms):
            out.append(BeachContract(row, terms))
    return out


def contract(session, contract_id: str) -> BeachContract:
    """One active beach contract the caller may see; 404 otherwise."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord as C

    row = session.get(C, contract_id)
    if row is None or row.retired_at_utc is not None:
        raise BeachError("contract_not_found", "no active contract with this id in your books",
                         404)
    if row.contract_kind != kinds.BEACH_SUPPLY:
        raise BeachError("not_a_beach_contract", f"{contract_id} is a {row.contract_kind}, "
                         "not a beach supply contract", 404)
    terms = kinds.terms_of(row.contract_kind, row.kind_terms)
    if not isinstance(terms, BeachSupplyTerms):
        raise BeachError("contract_terms_unreadable",
                         "the stored terms of this contract no longer validate; edit the "
                         "contract to correct them", 409)
    return BeachContract(row, terms)


def _in_period(item: BeachContract, day: date) -> None:
    if not item.terms.delivers_on(day):
        raise BeachError("gas_day_outside_contract",
                         f"{day} is outside the contract's period "
                         f"{item.terms.period_start}..{item.terms.period_end}")


def _decimal(value: Any, name: str) -> Decimal:
    try:
        out = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise BeachError("not_a_number", f"{name} {value!r} is not a number") from exc
    if not out.is_finite():
        raise BeachError("not_a_number", f"{name} {value!r} is not a number")
    return out


def _aware(moment: datetime | None, fallback: datetime) -> datetime:
    if moment is None:
        return fallback
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return _aware(moment, moment).astimezone(UTC).isoformat()


def _s(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value.quantize(_MWH).normalize(), "f")
    return "0" if text in {"-0", ""} else text


# --------------------------------------------------------------------------- daily records


def _quantity_unit(item: BeachContract, unit: str | None) -> str:
    unit = unit or item.terms.quantity_unit
    if unit not in {"MWh/d", "th/d", "kWh/h", "kWh/d"}:
        raise BeachError("unit_not_read", f"quantity unit {unit!r} is not th/d, MWh/d, kWh/d "
                         "or kWh/h")
    return unit


def _mirror_delivery(session, item: BeachContract, day: date, *, nominated: float | None = None,
                     allocated: float | None = None, reference: str, now: datetime) -> None:
    from eurogas_nexus.db.models import ContractDeliveryRecord

    row = session.get(ContractDeliveryRecord, (item.contract_id, day))
    if row is None:
        row = ContractDeliveryRecord(
            contract_id=item.contract_id, gas_day=day, source_system="beach-records",
            source_reference=reference, point=item.terms.entry_point.name, updated_at_utc=now,
        )
        session.add(row)
    if nominated is not None:
        row.nominated_mwh = nominated
    if allocated is not None:
        row.allocated_mwh = allocated
    row.source_reference = reference
    row.updated_at_utc = now


def record_quantity(session, principal: Any, contract_id: str, *, kind: str, gas_day: date,
                    quantity: Any, unit: str | None, received_at: datetime | None,
                    origin: str = "hand", source_reference: str | None = None,
                    note: str | None = None, now: datetime,
                    simulated: bool = False) -> dict[str, Any]:
    """Record the seller's nomination received, or the allocation, for one gas day (a revision).

    ``origin`` ``hand`` (typed by a person) or ``import`` (read from a file or system, with its
    reference). The newest revision is mirrored to ``contract_daily_deliveries`` in MWh.
    """

    from eurogas_nexus.db.models import BeachDailyQuantityRecord as Q
    from eurogas_nexus.db.repositories.audit import record_audit_event

    if kind not in {"nomination", "allocation"}:
        raise BeachError("unknown_kind", "kind is nomination or allocation")
    if origin not in {"hand", "import"}:
        raise BeachError("unknown_origin", "origin is hand or import")
    if origin == "import" and not source_reference:
        raise BeachError("source_reference_required", "an imported figure names its source")
    item = contract(session, contract_id)
    _in_period(item, gas_day)
    unit = _quantity_unit(item, unit)
    value = _decimal(quantity, "quantity")
    if value < 0 or value > Decimal(100_000_000):
        raise BeachError("quantity_out_of_range", "a quantity is between 0 and 100,000,000")
    hours = gas_day_hours(gas_day)
    mwh = to_mwh(value, unit, hours)
    revision = (
        session.query(Q.revision)
        .filter(Q.contract_id == contract_id, Q.gas_day == gas_day, Q.kind == kind)
        .order_by(Q.revision.desc())
        .limit(1)
        .scalar()
    ) or 0
    actor = _actor(principal)
    row = Q(
        quantity_id=uuid.uuid4().hex, contract_id=contract_id, kind=kind,
        book_id=item.row.book_id, gas_day=gas_day, revision=revision + 1, quantity=value,
        quantity_unit=unit, quantity_mwh=mwh.quantize(Decimal("0.000001")),
        received_at_utc=_aware(received_at, now), origin=origin, recorded_by=actor,
        recorded_at_utc=now, source_reference=source_reference, note=note, simulated=simulated,
    )
    session.add(row)
    reference = f"beach_{kind}:{row.quantity_id}"
    _mirror_delivery(session, item, gas_day, reference=reference, now=now,
                     **{"nominated" if kind == "nomination" else "allocated": float(mwh)})
    record_audit_event(
        session, event_type="desk.beach", principal=actor, action=f"beach.{kind}.record",
        resource=f"contract:{contract_id}:{gas_day.isoformat()}", outcome="recorded",
        permission="gas_day.record",
        detail=(f"{'entered by hand' if origin == 'hand' else 'imported'}; revision "
                f"{revision + 1}; {value} {unit}"),
        after_summary={"quantity": str(value), "unit": unit, "revision": revision + 1,
                       "origin": origin, "received_at_utc": _iso(row.received_at_utc)},
    )
    return {
        "quantity_id": row.quantity_id, "kind": kind, "gas_day": gas_day.isoformat(),
        "revision": revision + 1, "quantity": str(value), "unit": unit,
        "mwh": _s(mwh), "origin": origin, "recorded_by": actor,
        "recorded_at_utc": now.isoformat(), "received_at_utc": _iso(row.received_at_utc),
    }


def record_capacity(session, principal: Any, contract_id: str, *, stage_key: str,
                    first_gas_day: date, last_gas_day: date | None, quantity: Any,
                    unit: str | None, price: Any | None, price_unit: str | None,
                    booked_by: str | None, booked_at: datetime | None,
                    acquired_via: str = "auction", reference: str | None = None,
                    note: str | None = None, now: datetime,
                    simulated: bool = False) -> dict[str, Any]:
    """Record entry capacity booked on the platform for one stage of the plan (audited).

    The booking is made on the capacity platform, not here. ``booked_by`` is who booked it (a
    trader's name, or the scheduling agent); the person recording it is kept as well.
    """

    from eurogas_nexus.db.models import CapacityBookingRecord
    from eurogas_nexus.db.repositories.audit import record_audit_event
    from eurogas_nexus.domain.route_cost.tariff_units import parse_unit

    item = contract(session, contract_id)
    stage = item.terms.stage(stage_key)
    if stage is None:
        keys = ", ".join(s.key for s in item.terms.capacity.stages)
        raise BeachError("unknown_stage", f"the capacity plan's stages are {keys}")
    last = last_gas_day or first_gas_day
    if last < first_gas_day:
        raise BeachError("period_reversed", "last_gas_day is before first_gas_day")
    if (last - first_gas_day).days > 400:
        raise BeachError("period_too_long", "a booking covers at most a gas year")
    unit = unit or item.terms.capacity.capacity_unit
    if unit not in {"kWh/d", "kWh/h", "MWh/d", "th/d"}:
        raise BeachError("unit_not_read", f"capacity unit {unit!r} is not kWh/d, kWh/h, MWh/d "
                         "or th/d")
    value = _decimal(quantity, "quantity")
    if value <= 0 or value > Decimal(10_000_000_000):
        raise BeachError("quantity_out_of_range", "a capacity is above 0")
    price_value = None if price is None else _decimal(price, "price")
    currency = None
    if price_value is not None:
        parsed = parse_unit(price_unit)
        if parsed is None:
            raise BeachError("unit_not_read", f"price unit {price_unit!r} is not a tariff unit "
                             "the product reads (p/kWh/d, EUR/(kWh/h)/y, GBP/MWh)")
        currency = parsed.currency
    if acquired_via not in {"auction", "long_term", "allocation", "secondary", "fcfs",
                            "bilateral"}:
        raise BeachError("unknown_acquisition", "acquired_via is auction, long_term, "
                         "allocation, secondary, fcfs or bilateral")
    actor = _actor(principal)
    external = uuid.uuid4().hex[:24]
    booking_id = f"BEACH:{external}"
    canonical = json.dumps({
        "contract": contract_id, "stage": stage_key, "first": first_gas_day.isoformat(),
        "last": last.isoformat(), "quantity": str(value), "unit": unit,
        "price": None if price_value is None else str(price_value), "price_unit": price_unit,
    }, sort_keys=True)
    row = CapacityBookingRecord(
        booking_id=booking_id, source_system="BEACH", external_id=external,
        book_id=item.row.book_id, kind="entry", facility_kind="point",
        facility_id=item.terms.entry_point.key, facility_name=item.terms.entry_point.name,
        operator=None, direction="ENTRY", product=stage.product.upper(), firmness="firm",
        acquired_via=acquired_via, first_gas_day=first_gas_day, last_gas_day=last,
        quantity=float(value), quantity_unit=unit, quantity_basis="per_day",
        price=None if price_value is None else float(price_value),
        price_unit=price_unit if price_value is not None else None, currency=currency,
        counterparty=None,
        source_reference=reference or (_SOURCE_SIMULATED if simulated else _SOURCE_HAND),
        content_hash=hashlib.sha256(canonical.encode()).hexdigest(),
        recorded_at_utc=now, updated_at_utc=now, released_at_utc=None,
        contract_id=contract_id, stage_key=stage_key,
        booked_by=booked_by or actor, booked_at_utc=_aware(booked_at, now), recorded_by=actor,
        simulated=simulated,
    )
    session.add(row)
    record_audit_event(
        session, event_type="desk.beach", principal=actor, action="beach.capacity.record",
        resource=f"contract:{contract_id}:capacity:{booking_id}", outcome="recorded",
        permission="gas_day.record",
        detail=f"stage {stage_key}; {value} {unit} {first_gas_day}..{last}; booked by "
               f"{row.booked_by}; recorded by hand",
        after_summary={"stage": stage_key, "quantity": str(value), "unit": unit,
                       "price": None if price_value is None else str(price_value),
                       "price_unit": price_unit},
    )
    return _booking_payload(row)


def _booking_payload(row: Any) -> dict[str, Any]:
    return {
        "booking_id": row.booking_id,
        "contract_id": row.contract_id,
        "stage": row.stage_key,
        "product": (row.product or "").lower() or None,
        "first_gas_day": row.first_gas_day.isoformat(),
        "last_gas_day": row.last_gas_day.isoformat(),
        "quantity": _s(Decimal(str(row.quantity))),
        "unit": row.quantity_unit,
        "price": None if row.price is None else format(Decimal(str(row.price)).normalize(), "f"),
        "price_unit": row.price_unit,
        "booked_by": row.booked_by,
        "booked_at_utc": _iso(row.booked_at_utc),
        "recorded_by": row.recorded_by,
        "confirmed": row.confirmed_at_utc is not None,
        "confirmed_by": row.confirmed_by,
        "confirmed_at_utc": _iso(row.confirmed_at_utc),
        "confirmation_reference": row.confirmation_reference,
        "source": row.source_reference,
        "simulated": bool(row.simulated),
    }


def confirm_capacity(session, principal: Any, contract_id: str, booking_id: str, *,
                     reference: str | None, confirmed_at: datetime | None,
                     now: datetime) -> dict[str, Any]:
    """Record that the platform confirmed a booking (who recorded it, when, its reference)."""

    from eurogas_nexus.db.models import CapacityBookingRecord
    from eurogas_nexus.db.repositories.audit import record_audit_event

    contract(session, contract_id)
    row = session.get(CapacityBookingRecord, booking_id)
    if row is None or row.contract_id != contract_id:
        raise BeachError("booking_not_found", "no booking with this id for this contract", 404)
    if row.confirmed_at_utc is not None:
        raise BeachError("already_confirmed", f"confirmed by {row.confirmed_by} at "
                         f"{_iso(row.confirmed_at_utc)}", 409)
    actor = _actor(principal)
    row.confirmed_by = actor
    row.confirmed_at_utc = _aware(confirmed_at, now)
    row.confirmation_reference = reference
    row.updated_at_utc = now
    record_audit_event(
        session, event_type="desk.beach", principal=actor, action="beach.capacity.confirm",
        resource=f"contract:{contract_id}:capacity:{booking_id}", outcome="confirmed",
        permission="gas_day.record", detail=f"reference={reference or ''}; entered by hand",
    )
    return _booking_payload(row)


def record_instruction(session, principal: Any, contract_id: str, *, gas_day: date,
                       status: str, quantity: Any | None, unit: str | None,
                       note: str | None, now: datetime,
                       sent_at: datetime | None = None) -> dict[str, Any]:
    """Record the instruction to the scheduling agent: prepared, marked as sent, or confirmed.

    The product never sends it: ``sent`` records that a person sent it (who, when it was
    recorded, and ``sent_at``, when it was actually sent, which the deadlines are read
    against); ``confirmed`` records the quantity the scheduling agent confirmed.
    """

    from eurogas_nexus.db.models import GasDayNominationEventRecord
    from eurogas_nexus.db.repositories.audit import record_audit_event

    if status not in INSTRUCTION_STATUS:
        raise BeachError("unknown_status", "status is prepared, sent or confirmed")
    item = contract(session, contract_id)
    _in_period(item, gas_day)
    if status == "confirmed" and quantity is None:
        raise BeachError("quantity_required", "a confirmation states the confirmed quantity")
    if sent_at is not None:
        if status != "sent":
            raise BeachError("sent_at_only_when_sent", "a sent time is stated when the "
                             "instruction is marked as sent")
        if sent_at.tzinfo is None:
            raise BeachError("sent_at_zone", "state the sent time with its time zone")
        sent_at = sent_at.astimezone(UTC)
        if sent_at > now + timedelta(minutes=2):
            raise BeachError("sent_at_future", "the sent time is later than now")
        if sent_at.date() < gas_day - timedelta(days=40):
            raise BeachError("sent_at_out_of_range", "the sent time is more than 40 days "
                             "before the gas day")
    mwh = None
    value = None
    unit = _quantity_unit(item, unit)
    if quantity is not None:
        value = _decimal(quantity, "quantity")
        if value < 0:
            raise BeachError("quantity_out_of_range", "a quantity is 0 or more")
        mwh = to_mwh(value, unit, gas_day_hours(gas_day))
    actor = _actor(principal)
    row = GasDayNominationEventRecord(
        event_id=uuid.uuid4().hex, gas_day=gas_day, line_ref=f"contract:{contract_id}",
        hub=item.terms.hub, book_id=item.row.book_id, step="nomination",
        status=INSTRUCTION_STATUS[status], quantity_mwh=None if mwh is None else float(mwh),
        agent=AGENT, origin="manual", recorded_by=actor, recorded_at_utc=now,
        note=(f"[{value} {unit}] " if value is not None else "") + (note or ""),
        source_system="manual", direction="in", point=item.terms.entry_point.name,
        sent_at_utc=sent_at,
    )
    session.add(row)
    record_audit_event(
        session, event_type="desk.beach", principal=actor,
        action=f"beach.instruction.{status}",
        resource=f"contract:{contract_id}:{gas_day.isoformat()}:nomination", outcome=status,
        permission="gas_day.record",
        detail=(f"entered by hand; nothing was sent by the product; quantity="
                f"{'' if value is None else f'{value} {unit}'}; sent_at="
                f"{'' if sent_at is None else sent_at.isoformat()}"),
    )
    out = {
        "event_id": row.event_id, "gas_day": gas_day.isoformat(), "status": status,
        "quantity": None if value is None else str(value), "unit": unit,
        "mwh": _s(mwh), "agent": AGENT, "recorded_by": actor,
        "recorded_at_utc": now.isoformat(), "origin": "manual",
        "sent_at_utc": None if sent_at is None else sent_at.isoformat(),
    }
    if status == "sent":
        out["timing"] = instruction_timing(item.terms, gas_day, sent_at=sent_at,
                                           recorded_at=now)
    return out


def _period_of(text: str) -> tuple[str, str]:
    text = text.strip()
    try:
        if len(text) == 7:
            datetime.strptime(text, "%Y-%m")
            return "month", text
        return "gas_day", date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise BeachError("period_not_read", f"period {text!r} is a gas day (YYYY-MM-DD) or a "
                         "month (YYYY-MM)") from exc


def _benchmark_unit(unit: str) -> str:
    from eurogas_nexus.domain.market.units import UnitConversionError, canonical_price_unit

    try:
        return canonical_price_unit(unit)
    except UnitConversionError as exc:
        raise BeachError("unit_not_read", f"price unit {unit!r} is not one the product reads"
                         ) from exc


def _add_benchmark(session, *, series: str, period: str, value: Decimal, unit: str,
                   licence: str, origin: str, actor: str, now: datetime,
                   source_file: str | None, note: str | None, simulated: bool) -> Any:
    from eurogas_nexus.db.models import BeachBenchmarkValueRecord as B

    kind, period = _period_of(period)
    revision = (
        session.query(B.revision)
        .filter(B.series == series, B.period == period)
        .order_by(B.revision.desc())
        .limit(1)
        .scalar()
    ) or 0
    row = B(
        value_id=uuid.uuid4().hex, series=series, period_kind=kind, period=period,
        revision=revision + 1, value=value, unit=unit, licence=licence, origin=origin,
        entered_by=actor, entered_at_utc=now, source_file=source_file, note=note,
        simulated=simulated,
    )
    session.add(row)
    return row


def _check_series(series: str) -> str:
    import re

    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", series or ""):
        raise BeachError("series_not_read", "a series key is lower case letters, digits, '-' "
                         "and '_' (at most 32)")
    return series


def record_benchmark(session, principal: Any, *, series: str, period: str, value: Any,
                     unit: str, licence: str, note: str | None, now: datetime,
                     simulated: bool = False) -> dict[str, Any]:
    """Record one benchmark value typed by hand (a new revision; audited)."""

    from eurogas_nexus.db.repositories.audit import record_audit_event

    if licence not in {"licensed", "public"}:
        raise BeachError("unknown_licence", "licence is licensed or public")
    series = _check_series(series)
    number = _decimal(value, "value")
    unit = _benchmark_unit(unit)
    actor = _actor(principal)
    row = _add_benchmark(session, series=series, period=period, value=number, unit=unit,
                         licence=licence, origin="hand", actor=actor, now=now,
                         source_file=None, note=note, simulated=simulated)
    record_audit_event(
        session, event_type="desk.beach", principal=actor, action="beach.benchmark.record",
        resource=f"benchmark:{series}:{row.period}", outcome="recorded",
        permission="portfolio.write",
        detail=f"entered by hand; revision {row.revision}; {licence}",
    )
    return _benchmark_payload(row)


def import_benchmarks(session, principal: Any, *, content: str, file_name: str, licence: str,
                      now: datetime) -> dict[str, Any]:
    """Import benchmark values from the customer's own exported file (CSV).

    Columns ``series,period,value,unit`` (``note`` optional), one value per row. The file's name
    and SHA-256 are kept with each value; the file itself is not stored. Rows that cannot be
    read are listed and nothing is imported unless every row reads.
    """

    from eurogas_nexus.db.repositories.audit import record_audit_event

    if licence not in {"licensed", "public"}:
        raise BeachError("unknown_licence", "licence is licensed or public")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    reader = csv.DictReader(io.StringIO(content))
    needed = {"series", "period", "value", "unit"}
    if not reader.fieldnames or not needed <= {name.strip() for name in reader.fieldnames}:
        raise BeachError("columns_missing", "the file's columns are series, period, value, unit")
    parsed = []
    problems = []
    for number, raw in enumerate(reader, start=2):
        if number - 1 > MAX_IMPORT_ROWS:
            raise BeachError("file_too_long", f"at most {MAX_IMPORT_ROWS} rows a file")
        row = {key.strip(): (val or "").strip() for key, val in raw.items() if key}
        try:
            parsed.append({
                "series": _check_series(row["series"]),
                "period": _period_of(row["period"])[1],
                "value": _decimal(row["value"], "value"),
                "unit": _benchmark_unit(row["unit"]),
                "note": row.get("note") or None,
            })
        except BeachError as exc:
            problems.append({"row": number, "code": exc.code, "message": exc.detail})
    if problems:
        raise BeachError("rows_not_read", f"{len(problems)} row(s) not read; nothing imported",
                         rows=problems[:50])
    if not parsed:
        raise BeachError("file_empty", "the file holds no values")
    actor = _actor(principal)
    source = f"{Path(file_name).name[:180]} sha256:{digest}"
    rows = [
        _add_benchmark(session, series=item["series"], period=item["period"],
                       value=item["value"], unit=item["unit"], licence=licence,
                       origin="import", actor=actor, now=now, source_file=source,
                       note=item["note"], simulated=False)
        for item in parsed
    ]
    record_audit_event(
        session, event_type="desk.beach", principal=actor, action="beach.benchmark.import",
        resource=f"benchmark-file:{digest[:16]}", outcome="imported",
        permission="portfolio.write",
        detail=f"{len(rows)} values from the customer's file {Path(file_name).name[:120]}; "
               f"{licence}",
    )
    return {"imported": len(rows), "file": Path(file_name).name, "sha256": digest,
            "licence": licence, "series": sorted({row.series for row in rows})}


def _benchmark_payload(row: Any) -> dict[str, Any]:
    return {
        "value_id": row.value_id, "series": row.series, "period": row.period,
        "period_kind": row.period_kind, "revision": row.revision,
        "value": format(Decimal(row.value).normalize(), "f"), "unit": row.unit,
        "licence": row.licence, "origin": row.origin,
        "hand_entered": row.origin == "hand", "entered_by": row.entered_by,
        "entered_at_utc": _iso(row.entered_at_utc), "source_file": row.source_file,
        "simulated": bool(row.simulated),
    }


def benchmark_values(session, *, series: str | None = None,
                     since: str | None = None) -> list[dict[str, Any]]:
    """The newest revision of each benchmark period, newest period first (at most 400)."""

    from eurogas_nexus.db.models import BeachBenchmarkValueRecord as B

    query = session.query(B)
    if series:
        query = query.filter(B.series == _check_series(series))
    if since:
        query = query.filter(B.period >= _period_of(since)[1])
    newest: dict[tuple[str, str], Any] = {}
    for row in query.order_by(B.series, B.period, B.revision).all():
        newest[(row.series, row.period)] = row
    rows = sorted(newest.values(), key=lambda row: (row.period, row.series), reverse=True)
    return [_benchmark_payload(row) for row in rows[:400]]


# --------------------------------------------------------------------------- reading records


def _latest_quantities(session, contract_id: str, days: list[date], kind: str) -> dict:
    from eurogas_nexus.db.models import BeachDailyQuantityRecord as Q

    rows = (
        session.query(Q)
        .filter(Q.contract_id == contract_id, Q.gas_day.in_(days), Q.kind == kind)
        .all()
    )
    latest: dict[date, Any] = {}
    for row in rows:
        if row.gas_day not in latest or row.revision > latest[row.gas_day].revision:
            latest[row.gas_day] = row
    return latest


def _quantity_input(row: Any, name: str) -> Input:
    hand = row.origin == "hand"
    source = (_SOURCE_SIMULATED if row.simulated else
              (_SOURCE_HAND if hand else f"imported: {row.source_reference}"))
    return Input(
        name=name, value=Decimal(row.quantity), unit=row.quantity_unit,
        source=f"{source} (revision {row.revision}, recorded by {row.recorded_by})",
        hand_entered=hand, as_of=_iso(row.received_at_utc), simulated=bool(row.simulated),
        ref=f"beach_{row.kind}:{row.quantity_id}",
    )


def _bookings(session, contract_id: str, first: date, last: date) -> list[Any]:
    from eurogas_nexus.db.models import CapacityBookingRecord as B

    return (
        session.query(B)
        .filter(B.contract_id == contract_id, B.released_at_utc.is_(None))
        .filter(B.first_gas_day <= last, B.last_gas_day >= first)
        .order_by(B.booked_at_utc, B.booking_id)
        .all()
    )


def _holdings(bookings: list[Any], day: date) -> list[Holding]:
    return [
        Holding(
            booking_id=row.booking_id, stage_key=row.stage_key,
            quantity=Decimal(str(row.quantity)), unit=row.quantity_unit,
            product=(row.product or "").lower() or None,
            price=None if row.price is None else Decimal(str(row.price)),
            price_unit=row.price_unit, confirmed=row.confirmed_at_utc is not None,
            simulated=bool(getattr(row, "simulated", False)),
        )
        for row in bookings
        if row.first_gas_day <= day <= row.last_gas_day and row.quantity_basis == "per_day"
    ]


def _instruction_events(session, contract_id: str, days: list[date]) -> dict[date, list[Any]]:
    from eurogas_nexus.db.models import GasDayNominationEventRecord as E

    rows = (
        session.query(E)
        .filter(E.line_ref == f"contract:{contract_id}", E.gas_day.in_(days),
                E.step == "nomination")
        .order_by(E.recorded_at_utc, E.event_id)
        .all()
    )
    # Recorded in the same instant, a later step of the instruction is the later record.
    rank = {"to_send": 0, "sent": 1, "confirmed": 2}
    rows.sort(key=lambda row: (row.recorded_at_utc, rank.get(row.status, 0)))
    out: dict[date, list[Any]] = {}
    for row in rows:
        out.setdefault(row.gas_day, []).append(row)
    return out


def _confirmed_input(item: BeachContract, events: list[Any], day: date) -> Input | None:
    confirmed = [row for row in events if row.status == "confirmed"
                 and row.quantity_mwh is not None]
    if not confirmed:
        return None
    row = confirmed[-1]
    hours = gas_day_hours(day)
    value = from_mwh(Decimal(str(row.quantity_mwh)), item.terms.quantity_unit, hours)
    hand = row.origin == "manual"
    return Input(
        name="confirmed", value=value.quantize(_MWH), unit=item.terms.quantity_unit,
        source=(f"{AGENT}'s confirmation, {'entered by hand' if hand else 'imported'} "
                f"by {row.recorded_by}"),
        hand_entered=hand, as_of=_iso(row.recorded_at_utc), ref=f"gas_day_event:{row.event_id}",
    )


def _instruction(item: BeachContract, events: list[Any], day: date) -> dict[str, Any]:
    if not events:
        return {"status": "not_prepared", "agent": AGENT, "source": None, "as_of": None,
                "note": "nothing recorded for this gas day",
                "deadlines": instruction_deadlines(item.terms, day)}
    latest = events[-1]
    sent = next((row for row in reversed(events) if row.status == "sent"), None)
    hours = gas_day_hours(day)
    quantity = None
    with_quantity = next((row for row in reversed(events) if row.quantity_mwh is not None
                          and row.status in {"to_send", "sent"}), None)
    if with_quantity is not None:
        quantity = {
            "value": _s(from_mwh(Decimal(str(with_quantity.quantity_mwh)),
                                 item.terms.quantity_unit, hours)),
            "unit": item.terms.quantity_unit,
            "source": f"entered by hand by {with_quantity.recorded_by}",
            "as_of": _iso(with_quantity.recorded_at_utc),
        }
    confirmed = _confirmed_input(item, events, day)
    return {
        "status": _STATUS_WORDS.get(latest.status, latest.status),
        "agent": AGENT,
        "quantity": quantity,
        "sent_by": sent.recorded_by if sent else None,
        "sent_at_utc": _iso(sent.sent_at_utc) if sent else None,
        "sent_recorded_at_utc": _iso(sent.recorded_at_utc) if sent else None,
        "timing": None if sent is None else instruction_timing(
            item.terms, day, sent_at=sent.sent_at_utc, recorded_at=sent.recorded_at_utc),
        "deadlines": instruction_deadlines(item.terms, day),
        "confirmed_quantity": None if confirmed is None else {
            "value": _s(confirmed.value), "unit": confirmed.unit, "source": confirmed.source,
            "as_of": confirmed.as_of,
        },
        "source": "entered by hand" if latest.origin == "manual" else "imported",
        "as_of": _iso(latest.recorded_at_utc),
        "note": "recorded here; the product does not send instructions",
    }


def _deliveries(session, contract_id: str, days: list[date]) -> dict[date, Any]:
    from eurogas_nexus.db.models import ContractDeliveryRecord

    rows = (
        session.query(ContractDeliveryRecord)
        .filter(ContractDeliveryRecord.contract_id == contract_id,
                ContractDeliveryRecord.gas_day.in_(days))
        .all()
    )
    return {row.gas_day: row for row in rows}


def _allocation_input(item: BeachContract, allocations: dict, deliveries: dict,
                      day: date) -> Input | None:
    row = allocations.get(day)
    if row is not None:
        return _quantity_input(row, "allocation")
    delivery = deliveries.get(day)
    if delivery is None or delivery.allocated_mwh is None:
        return None
    value = from_mwh(Decimal(str(delivery.allocated_mwh)), item.terms.quantity_unit,
                     gas_day_hours(day))
    return Input(
        name="allocation", value=value.quantize(_MWH), unit=item.terms.quantity_unit,
        source=f"{delivery.source_system}: {delivery.source_reference}",
        as_of=_iso(delivery.updated_at_utc), ref=f"contract_daily_delivery:{day.isoformat()}",
    )


def _benchmark_input(session, item: BeachContract, day: date,
                     cache: dict[Any, Any] | None = None) -> tuple[Input | None, str | None]:
    """The day's benchmark and, when none is held, why.

    A value typed by hand or imported for the period comes first. Otherwise a ``public``
    series is read from the public prices the product holds under the firm's consent, formed
    as the methodology in force says (``application/benchmark_methodology``); a licensed
    series enters only through the customer's own entitlement and is never read.
    """

    from eurogas_nexus.db.models import BeachBenchmarkValueRecord as B

    benchmark = item.terms.benchmark
    if benchmark is None:
        return None, None
    _kind, period = benchmark_period(item.terms, day)
    row = (
        session.query(B)
        .filter(B.series == benchmark.series, B.period == period)
        .order_by(B.revision.desc())
        .first()
    )
    if row is None:
        if benchmark.licence != "public":
            return None, None
        from eurogas_nexus.application.benchmark_methodology import public_benchmark

        return public_benchmark(session, item.terms, day, cache)
    if row.simulated:
        source = _SOURCE_SIMULATED
    elif row.origin == "hand":
        source = f"{_SOURCE_HAND} by {row.entered_by}"
    else:
        source = f"imported from the customer's file {row.source_file}"
    return Input(
        name="benchmark", value=Decimal(row.value), unit=row.unit,
        source=f"{benchmark.label}: {source} (revision {row.revision})",
        hand_entered=row.origin == "hand", as_of=_iso(row.entered_at_utc),
        simulated=bool(row.simulated), licensed=row.licence == "licensed",
        ref=f"beach_benchmark:{row.value_id}",
    ), None


def _days(first: date, last: date) -> list[date]:
    if last < first:
        raise BeachError("period_reversed", "the period ends before it starts")
    count = (last - first).days + 1
    if count > MAX_DAYS:
        raise BeachError("period_too_long", f"at most {MAX_DAYS} gas days a read")
    return [first + timedelta(days=offset) for offset in range(count)]


@dataclass
class DayView:
    """Everything recorded for one gas day of one contract, read once."""

    day: date
    hours: Decimal
    nomination: Input | None
    allocation: Input | None
    confirmed: Input | None
    instruction: dict[str, Any]
    holdings: list[Holding]
    bookings: list[Any]
    benchmark: Input | None
    flow: ExpectedFlow
    #: Why no benchmark is held for the day, when that is known.
    benchmark_missing: str | None = None


def day_views(session, item: BeachContract, days: list[date]) -> list[DayView]:
    nominations = _latest_quantities(session, item.contract_id, days, "nomination")
    allocations = _latest_quantities(session, item.contract_id, days, "allocation")
    deliveries = _deliveries(session, item.contract_id, days)
    events = _instruction_events(session, item.contract_id, days)
    bookings = _bookings(session, item.contract_id, days[0], days[-1])
    cache: dict[Any, Any] = {}
    out = []
    for day in days:
        benchmark, missing = _benchmark_input(session, item, day, cache)
        nomination = nominations.get(day)
        nomination_input = None if nomination is None else _quantity_input(nomination,
                                                                            "nomination")
        if nomination_input is not None:
            flow = ExpectedFlow(nomination_input.value, nomination_input.unit, "nomination",
                                nomination_input.source)
        else:
            flow = ExpectedFlow(item.terms.dcq, item.terms.quantity_unit, "contract_quantity",
                                "contract terms (no nomination received)")
        day_events = events.get(day, [])
        out.append(DayView(
            day=day, hours=gas_day_hours(day), nomination=nomination_input,
            allocation=_allocation_input(item, allocations, deliveries, day),
            confirmed=_confirmed_input(item, day_events, day),
            instruction=_instruction(item, day_events, day),
            holdings=_holdings(bookings, day),
            bookings=[row for row in bookings if row.first_gas_day <= day <= row.last_gas_day],
            benchmark=benchmark,
            flow=flow,
            benchmark_missing=missing,
        ))
    return out


# --------------------------------------------------------------------------- reads


def contract_payload(item: BeachContract) -> dict[str, Any]:
    terms = item.terms
    return {
        "contract_id": item.contract_id,
        "contract_name": item.row.contract_name,
        "book_id": item.row.book_id,
        "seller": terms.seller_name,
        "entry_point": {"name": terms.entry_point.name, "key": terms.entry_point.key,
                        "system": terms.entry_point.system},
        "hub": terms.hub,
        "dcq": {"value": _s(terms.dcq), "unit": terms.quantity_unit},
        "price": terms.price_terms.words(),
        "benchmark": None if terms.benchmark is None else {
            "series": terms.benchmark.series, "licence": terms.benchmark.licence,
            "label": terms.benchmark.label},
        "booking_zone": terms.zone,
        "period": [terms.period_start.isoformat(), terms.period_end.isoformat()],
    }


def capacity_read(session, contract_id: str, first: date, last: date, *,
                  now: datetime) -> dict[str, Any]:
    """Capacity need against held per gas day and stage (``domain/beach/capacity``)."""

    item = contract(session, contract_id)
    views = day_views(session, item, _days(first, last))
    return {
        "contract": contract_payload(item),
        "days": [public(capacity_position(item.terms, view.day, view.flow, view.holdings,
                                          now=now, hours=view.hours)) for view in views],
        "bookings": [_booking_payload(row) for row in
                     _bookings(session, contract_id, first, last)],
        "as_of": now.isoformat(),
    }


def cost_read(session, contract_id: str, first: date, last: date, *,
              now: datetime) -> dict[str, Any]:
    """The cost of each gas day's gas at the contract price, with every input's source."""

    item = contract(session, contract_id)
    views = day_views(session, item, _days(first, last))
    days = [_cost(item, view) for view in views]
    totals: dict[str, Decimal] = {}
    missing = []
    for day in days:
        if day["_cost"] is None:
            missing.append(day["gas_day"])
        else:
            currency = day["cost"]["currency"]
            totals[currency] = totals.get(currency, Decimal(0)) + day["_cost"]
    period = (
        {"value": None, "reason": _not_available(days[0]["price"].get("reason", ""))
         if len(missing) == len(days) else
         f"not available: {len(missing)} gas day(s) without a price ({missing[0]} first)"}
        if missing else
        {"value": str(sum(totals.values(), Decimal(0))), "currency": next(iter(totals), None)}
    )
    return {
        "contract": contract_payload(item),
        "days": [strip(day) for day in days],
        "period": period,
        "hand_entered": sorted({name for day in days for name in day["hand_entered"]}),
        "fx_exposure": fx_exposure(days, _book_currency(session, item)),
        "simulated": any(day["simulated"] for day in days),
        "as_of": now.isoformat(),
    }


def _not_available(reason: str) -> str:
    return reason if reason.startswith("not available") else f"not available: {reason}"


def _book_currency(session, item: BeachContract) -> str | None:
    from eurogas_nexus.db.models import TradingBookRecord

    book = session.get(TradingBookRecord, item.row.book_id) if item.row.book_id else None
    return None if book is None else book.base_currency


def _cost(item: BeachContract, view: DayView) -> dict[str, Any]:
    return daily_cost(
        item.terms, view.day,
        quantities={"allocation": view.allocation, "confirmed": view.confirmed,
                    "nomination": view.nomination},
        benchmark=view.benchmark, hours=view.hours, benchmark_missing=view.benchmark_missing,
    )


def _cash_out(session, item: BeachContract, day: date) -> CashOut | None:
    """The day's cash-out for the imbalance line: the TSO's own prices for that gas day.

    Two-sided, as the network codes price it (UNC TPD Section F 1.2.1 and 2.3.1; Regulation
    (EU) 312/2014 Art. 22): a short day at the system buy price, a long day at the system sell
    price, each against the day's reference price (SAP at NBP, the weighted average price on
    the continent). Another day's published prices are never used for a settled line: where
    the gas day's own are not held, the firm's approved assumption is used and the line says
    it is an estimate.
    """

    from eurogas_nexus.application.gas_day import _published_cash_out, cash_out_assumption

    published = _published_cash_out(session, item.terms.hub, day)
    if (published and published.get("short_premium") is not None
            and published.get("gas_day") == day.isoformat()):
        return CashOut(
            short_premium=Decimal(str(published["short_premium"])),
            long_discount=(None if published.get("long_discount") is None
                           else Decimal(str(published["long_discount"]))),
            currency=published["currency"],
            source=f"published for {published['gas_day']} ({published['source_system']})",
            short_price=_dec_or_none(published.get("short_price")),
            long_price=_dec_or_none(published.get("long_price")),
            reference=_dec_or_none(published.get("reference")),
        )
    books = [item.row.book_id] if item.row.book_id else []
    approved = cash_out_assumption(session, books, item.terms.hub, day)
    if not approved or "set" not in approved:
        return None
    return CashOut(
        short_premium=(None if approved.get("short_premium") is None
                       else Decimal(str(approved["short_premium"]))),
        long_discount=(None if approved.get("long_discount") is None
                       else Decimal(str(approved["long_discount"]))),
        currency=approved["currency"],
        source=(f"estimate: approved assumption {approved['set']} v{approved['version']}; "
                f"the TSO's cash-out prices for {day} are not held"),
        estimate=True,
    )


def _dec_or_none(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def pass_back_read(session, contract_id: str, first: date, last: date, *,
                   now: datetime) -> dict[str, Any]:
    """The pass-back statement for a period, line by line (``domain/beach/pass_back``)."""

    item = contract(session, contract_id)
    records = []
    for view in day_views(session, item, _days(first, last)):
        flowed = view.allocation or view.confirmed or view.nomination
        flow = view.flow
        if flowed is not None:
            flow = ExpectedFlow(flowed.value, flowed.unit, flowed.name, flowed.source)
        settled = view.allocation is not None
        position = capacity_position(item.terms, view.day, flow, view.holdings, now=now,
                                     hours=view.hours, settled=settled)
        overrun = position["overrun"]
        overrun_working = overrun.get("basis")
        if flowed is not None and not settled and overrun_working:
            overrun_working = (f"estimate on the {flowed.name}, no allocation recorded: "
                               f"{overrun_working}")
        refs = [f"capacity_booking:{h.booking_id}" for h in view.holdings]
        if flowed is not None and flowed.ref:
            refs.append(flowed.ref)
        records.append(DayRecords(
            gas_day=view.day, holdings=view.holdings, flowed=flowed,
            confirmed=view.confirmed, allocated=view.allocation,
            overrun_cost=overrun.get("_amount"), overrun_currency=overrun.get("currency")
            or (item.terms.price_terms.currency if overrun.get("_amount") is not None else None),
            overrun_working=overrun_working,
            cash_out=_cash_out(session, item, view.day) if item.terms.pass_back_for(
                "imbalance") else None,
            hours=view.hours, refs={"overrun": refs},
        ))
    result = statement(item.terms, records)
    totals = result.pop("_totals")
    amounts = result.pop("_amounts")
    result["reconciles"] = sum(amounts, Decimal(0)) == sum(totals.values(), Decimal(0))
    return {
        "contract": contract_payload(item),
        "period": [first.isoformat(), last.isoformat()],
        **result,
        "terms": [term.model_dump(mode="json") for term in item.terms.pass_back],
        "note": "Amounts the seller bears under the contract, positive to the desk.",
        "as_of": now.isoformat(),
    }


def balance_read(session, caller: Any, contract_id: str, *, now: datetime) -> dict[str, Any]:
    """The contract's part in its book's balance at the hub, today and tomorrow."""

    from eurogas_nexus.application.gas_day import (
        _published_cash_out,
        cash_out_assumption,
        cost_of_nothing,
        gas_day_view,
        native_quantity,
    )

    item = contract(session, contract_id)
    view = gas_day_view(session, caller, now=now, all_books=True)
    hub = item.terms.hub
    ref = f"contract:{contract_id}"
    book = item.row.book_id or ""
    days = []
    for day in view.days:
        balance = view.balances[day].get(hub)
        lines = [line for line in (balance.lines if balance else [])
                 if (line.book_id or "") == book]
        parts = beach_balance.contribution(ref, [
            beach_balance.BalanceLine(
                ref=line.ref, direction="in" if str(line.direction).lower() == "in" else "out",
                mwh=Decimal(str(line.mwh)), kind=line.kind, label=line.label, basis=line.basis)
            for line in lines
        ])
        net = float(parts["imbalance_mwh"])
        cost = cost_of_nothing(net, cash_out_assumption(session, [book] if book else [], hub,
                                                        day), hub, None,
                               _published_cash_out(session, hub, day))
        days.append({
            "gas_day": day.isoformat(),
            "hub": hub,
            "book_id": item.row.book_id,
            "beach_intake": native_quantity(hub, float(parts["beach_intake_mwh"]), day),
            "other_in": native_quantity(hub, float(parts["other_in_mwh"]), day),
            "out": native_quantity(hub, float(parts["out_mwh"]), day),
            "imbalance": native_quantity(hub, net, day),
            "state": parts["state"],
            "cash_out": cost,
            "lines": parts["lines"],
            "simulated": any(line.simulated for line in lines),
        })
    return {"contract": contract_payload(item), "days": days, "as_of": now.isoformat(),
            "source": "the gas day's lines (My gas day) for the contract's book at the hub"}


def performance_read(session, caller: Any, *, first: date, last: date, now: datetime,
                     contract_id: str | None = None, marks: dict | None = None,
                     simulated_marks: bool | None = None) -> dict[str, Any]:
    """Benchmark-priced beach gas against the benchmark alone and benchmark + premium."""

    if marks is None:
        from eurogas_nexus.application.deal_capture import marks_for

        inputs, simulated_marks = marks_for(caller, first, last, now=now)
        marks = inputs.marks
    items = [contract(session, contract_id)] if contract_id else contracts(session)
    rows = []
    for item in items:
        days = [day for day in _days(first, last) if item.terms.delivers_on(day)]
        if not days:
            continue
        perf = []
        for view in day_views(session, item, days):
            perf.append(_performance_day(item, view, marks, bool(simulated_marks)))
        rows.append({"contract": contract_payload(item), **period_result(perf)})
    return {"period": [first.isoformat(), last.isoformat()], "contracts": rows,
            "as_of": now.isoformat()}


def _performance_day(item: BeachContract, view: DayView, marks: dict,
                     simulated: bool) -> PerformanceDay:
    from eurogas_nexus.domain.ontology.markets import quote_currency

    hub = item.terms.hub
    quantity = view.allocation or view.confirmed or view.nomination
    if quantity is None:
        quantity = Input("contract_quantity", item.terms.dcq, item.terms.quantity_unit,
                         "contract terms")
    mwh = to_mwh(quantity.value, quantity.unit, view.hours)
    mark = marks.get((hub, f"{view.day:%Y-%m}"))
    price = item.terms.price_terms
    currency = quote_currency(hub)
    fixed = None
    benchmark = None
    premium = None
    try:
        if price.basis == "fixed":
            fixed = price_in_mwh(Decimal(str(price.fixed_price)), price.unit)[0]
        else:
            premium = price_in_mwh(Decimal(str(price.premium)), price.unit)[0]
            if view.benchmark is not None:
                benchmark = price_in_mwh(view.benchmark.value, view.benchmark.unit)[0]
    except BeachUnitError:  # pragma: no cover - units validated on entry
        benchmark = None
    return PerformanceDay(
        gas_day=view.day.isoformat(), mwh=mwh,
        mark=None if mark is None else Decimal(repr(float(mark))).quantize(Decimal("0.0001")),
        mark_source="the book's mark (position ladder, one price per hub and month)",
        mark_simulated=(simulated or bool(view.benchmark and view.benchmark.simulated)
                        or bool(getattr(quantity, "simulated", False))),
        benchmark=None if benchmark is None else benchmark.quantize(Decimal("0.0001")),
        premium=None if premium is None else premium.quantize(Decimal("0.0001")),
        fixed_price=None if fixed is None else fixed.quantize(Decimal("0.0001")),
        currency=currency, quantity_basis=quantity.name,
    )


def pnl_block(session, caller: Any, *, day: date, marks: dict, simulated: bool,
              now: datetime) -> dict[str, Any] | None:
    """The beach contracts' month to date in the P&L read; None when the books hold none."""

    if not contracts(session):
        return None
    first = day.replace(day=1)
    return performance_read(session, caller, first=first, last=day, now=now, marks=marks,
                            simulated_marks=simulated)


def operations(session, *, now: datetime) -> dict[str, Any]:
    """Today's and tomorrow's gas day for every beach contract (the Operations timeline)."""

    from eurogas_nexus.domain.market.gas_day import gas_day_label

    today = date.fromisoformat(gas_day_label(now))
    days = [today, today + timedelta(days=1)]
    out_days = []
    items = contracts(session)
    per_contract = {item.contract_id: day_views(session, item, days) for item in items}
    for index, day in enumerate(days):
        rows = []
        for item in items:
            if not item.terms.delivers_on(day):
                continue
            view = per_contract[item.contract_id][index]
            rows.append(_operations_row(item, view, now))
        out_days.append({"gas_day": day.isoformat(), "label": ("today", "tomorrow")[index],
                         "contracts": rows})
    return {
        "gas_days": out_days,
        "as_of": now.isoformat(),
        "note": ("Recorded here and read back; the product sends no nomination, instruction "
                 "or booking."),
    }


def _operations_row(item: BeachContract, view: DayView, now: datetime) -> dict[str, Any]:
    position = capacity_position(item.terms, view.day, view.flow, view.holdings, now=now,
                                 hours=view.hours)
    stages = position["stages"]
    as_of_capacity = max((_iso(row.updated_at_utc) or "" for row in view.bookings),
                         default=None) or None
    nomination = view.nomination
    return {
        **contract_payload(item),
        "expected_flow": {
            "value": _s(view.flow.value), "unit": view.flow.unit,
            "basis": view.flow.basis, "source": view.flow.source,
            "as_of": nomination.as_of if nomination else None,
        },
        "nomination": (
            {"status": "received", "value": _s(nomination.value), "unit": nomination.unit,
             "source": nomination.source, "hand_entered": nomination.hand_entered,
             "as_of": nomination.as_of, "simulated": nomination.simulated}
            if nomination else
            {"status": "not_received", "value": None, "unit": item.terms.quantity_unit,
             "source": None, "as_of": None}
        ),
        "capacity": {
            "unit": position["unit"], "held": position["held"], "need": position["need"],
            "shortfall": position["shortfall"],
            "stages": [{key: stage[key] for key in ("key", "label", "product", "booked_by",
                                                     "target_pct", "need", "held",
                                                     "held_to_here", "shortfall", "status",
                                                     "unit")} | {
                "closes_local": stage["window"]["closes_local"],
                "zone": stage["window"]["zone"],
                "closes_at_utc": stage["window"]["closes_at_utc"]} for stage in stages],
            "source": "capacity bookings recorded for the contract",
            "as_of": as_of_capacity,
            "simulated": position["simulated"],
        },
        "next_deadline": position["next_deadline"],
        "overrun_if_unchanged": {k: v for k, v in position["overrun"].items()
                                 if not k.startswith("_")},
        "instruction": view.instruction,
        "confirmed_quantity": (view.instruction or {}).get("confirmed_quantity"),
        "allocation": None if view.allocation is None else {
            "value": _s(view.allocation.value), "unit": view.allocation.unit,
            "source": view.allocation.source, "as_of": view.allocation.as_of},
        "simulated": bool(position["simulated"] or (nomination and nomination.simulated)),
    }


__all__ = [
    "AGENT",
    "BeachError",
    "balance_read",
    "benchmark_values",
    "capacity_read",
    "confirm_capacity",
    "contract",
    "contract_payload",
    "contracts",
    "cost_read",
    "import_benchmarks",
    "operations",
    "pass_back_read",
    "performance_read",
    "pnl_block",
    "record_benchmark",
    "record_capacity",
    "record_instruction",
    "record_quantity",
    "templates",
]
