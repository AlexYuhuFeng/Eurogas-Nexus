"""Operations, one rolling timeline (web client stage 2): every physical flow per hub and gas day.

A read that composes what exists, with no storage of its own: the caller's gas-day lines and
hub balances (``application/gas_day.gas_day_view``, the same scope and lines as "My gas day" and
the daily balance) for today's gas day and the days after it, and the gas day checklist
(``application/gas_day_checklist``) for today and tomorrow, the two days a status can be
recorded for. Per hub:

- **rows**: one per flow (a contract or upstream delivery, an LNG send-out slot, a scheduled
  storage, offtake, import or export line, a trade), each with its quantity per gas day in the
  hub's desk unit, signed into the hub ``+`` and out ``-``, the basis it is known on, the book
  it belongs to and, for today and tomorrow, its recorded status (to instruct, instructed,
  confirmed by the scheduling agent, changed) with who recorded it and when;
- **days**: the hub's balance per gas day (in, out, net, its state within the band, the cost
  of leaving the net open at cash-out, with its basis) and the day's cut-offs.

Quantities are never added across hubs or across days. Nothing here nominates, books capacity
or sends anything (AGENTS.md rule 8): the instruction sheet is prepared from these lines on the
client, a person sends it to the scheduling agent and records it through
``POST /api/desk/gas-day/status``.

运营时间线：按枢纽与燃气日列出每条实物流（带状态）、平衡与截止时间；只读，不提交任何提名。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

#: How many gas days the timeline reads by default and at most.
DEFAULT_DAYS = 8
MAX_DAYS = 14
#: Today's and tomorrow's gas day: the days a status can be recorded for.
TRACKED_DAYS = 2
#: Checklist steps that are a line of the instruction sheet (what the agent nominates).
SHEET_STEPS = frozenset({"nomination", "renomination", "lng_send_out"})


def _row_key(line) -> str:
    """One row per flow across days: a schedule line's id changes per day, its flow does not."""

    if line.ref.startswith("schedule:"):
        return "|".join(("schedule", line.direction, line.kind, line.label, line.point or "",
                         line.book_id or ""))
    return line.ref


def _group(line) -> str:
    if line.venue is not None or line.ref.startswith("trade:") or line.prompt_trade:
        return "trades"
    if line.kind == "lng_send_out":
        return "send_out"
    if line.kind.startswith("storage"):
        return "storage"
    if line.kind in {"supply", "upstream"}:
        return "entry"
    return "other"


def _status_of(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if item is None:
        return None
    status = item["status"]
    return {
        "step": item["step"],
        "status": status["status"],
        "origin": status["origin"],
        "by": status["by"],
        "at_utc": status["at_utc"],
        "note": status["note"],
        "deadline": item.get("deadline"),
        "urgency": item.get("urgency"),
        "mismatch": item.get("mismatch"),
        "nominated": item.get("nominated"),
        "expected": item.get("expected"),
        # The whole line where this reader holds part of it: what the agent nominates.
        "expected_whole": item.get("expected_whole"),
        # What the desk recorded as instructed to the agent (sent or re-nominated by hand).
        "instructed": item.get("instructed"),
    }


def _hub_entry(hubs: dict, hub: str, day: date) -> dict[str, Any]:
    from eurogas_nexus.application.gas_day import native_quantity
    from eurogas_quant.ontology.markets import quote_currency

    return hubs.setdefault(hub, {
        "hub": hub,
        # The hub's desk unit, from the unit authority (th/d at NBP, MWh/d elsewhere).
        "unit": native_quantity(hub, 0.0, day)["unit"],
        "currency": quote_currency(hub),
        "rows": {},
        "days": {},
    })


def _place(entry: dict, line, day: date, book_names: dict, native_quantity, inward: str,
           status: dict[str, Any] | None) -> None:
    """Put one line on its row for the day. A row holds one line per day: a second line of
    the same flow on the day (another reference) takes its own row, with its own reference,
    status, basis and simulated flag, never summed into the first."""

    label = day.isoformat()
    base = _row_key(line)
    if line.owner is not None:
        base = f"owner|{base}"
    key, n = base, 1
    while key in entry["rows"] and label in entry["rows"][key]["days"] and \
            entry["rows"][key]["days"][label]["ref"] != line.ref:
        n += 1
        key = f"{base}#{n}"
    row = entry["rows"].setdefault(key, {
        "key": key,
        "ref": line.ref,
        "group": _group(line),
        "kind": line.kind,
        "direction": line.direction,
        "label": line.label,
        "point": line.point,
        "book_id": line.book_id or None,
        "book": book_names.get(line.book_id, line.book_id) or None,
        "cargo_id": (line.source_ref.split(":", 1)[1]
                     if (line.source_ref or "").startswith("cargo:") else None),
        # Whose gas: the desk's, or the cargo owner's on an agency send-out (shown apart).
        "whose": "owner" if line.owner is not None else "desk",
        "owner": line.owner,
        # A trade row's venue, and for today's prompt trades how many trades it sums.
        "venue": line.venue,
        "prompt_trade": line.prompt_trade,
        "trades": (int(line.label) if line.prompt_trade and line.label.isdigit()
                   else 1 if line.venue is not None else None),
        # Who the trades are with: one names the row, several are counted (round 3, R9).
        "counterparties": list(line.counterparties),
        "simulated": False,
        "days": {},
    })
    if line.counterparties:
        row["counterparties"] = sorted({*row["counterparties"], *line.counterparties})
    sign = 1.0 if line.direction == inward else -1.0
    row["days"][label] = {
        "gas_day": label,
        "ref": line.ref,
        "quantity": native_quantity(line.hub, sign * line.mwh, day),
        "basis": line.basis,
        "simulated": line.simulated,
        "status": status,
        "adjustments": [
            {"kind": adj.kind, "source": adj.source, "id": adj.ref,
             "asset": adj.label, "share_out_pct": round(adj.share * 100.0, 2),
             # What the outage took off the line, in the hub's unit (review round 3, R2).
             "quantity": native_quantity(line.hub, adj.mwh, day)}
            for adj in line.adjustments
        ],
    }
    if line.basis == "contract_quantity_less_outage":
        # The contract quantity before the outage, so the basis can say what the number is:
        # "contract quantity 81,891 less outage 60,833: expected 21,058".
        taken = sum(adj.mwh for adj in line.adjustments)
        row["days"][label]["contract_quantity"] = native_quantity(
            line.hub, sign * (line.mwh + taken), day)
    row["simulated"] = row["simulated"] or line.simulated


# ------------------------------------------------------------------ capacity held


#: A booking's per-day unit in MWh a day (``capacity_bookings.quantity_unit``); a slot, a pool
#: or storage space is listed without a comparison.
PER_DAY_MWH = {"MWh/d": 1.0, "kWh/d": 0.001, "GWh/d": 1000.0, "kWh/h": 0.024}


def _bookings(session, gas_days: list[date], now: datetime) -> list:
    """Capacity held on any of the days, in the caller's books (book isolation applies)."""

    try:
        from eurogas_nexus.application.capacity_costs import bookings_as_of

        return [record for record in bookings_as_of(session, as_of=now)
                if record.released_at_utc is None
                and record.first_gas_day <= gas_days[-1] and record.last_gas_day >= gas_days[0]]
    except Exception:  # noqa: BLE001 - no booking store: no capacity is paired
        return []


def _norm(text: str | None) -> str:
    import re

    words = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).split()
    while words and words[-1] in {"entry", "exit", "point", "terminal"}:
        words.pop()
    return " ".join(words)


def _point_id(hub: str, name: str | None) -> str | None:
    """The point's key as the capacity registers write it: ``<country>-<NAME>``."""

    from eurogas_quant.ontology.markets import find_market

    market = find_market(hub)
    country = (market.country if market else "") or ""
    norm = _norm(name)
    return f"{country.upper()}-{norm.upper().replace(' ', '-')}" if country and norm else None


def _pairs(record, hub: str, row: dict, terminal_ids: dict[str, str]) -> bool:
    """Whether a booking is the capacity a flow runs on: the same facility by its identifier
    (the terminal's id for a send-out; the point's key, or exactly its name, for an entry or
    exit point), the same direction, and the flow's own book (a booking held at firm level,
    with no book, serves every book)."""

    if record.book_id is not None and record.book_id != row["book_id"]:
        return False
    if record.facility_kind == "terminal":
        if row["group"] != "send_out":
            return False
        return terminal_ids.get(str(row["label"]).lower()) == record.facility_id
    if record.facility_kind != "point" or row["group"] in {"trades", "send_out"} or \
            not row["point"]:
        return False
    wanted = "in" if str(record.direction or "").upper() == "ENTRY" else "out"
    if row["direction"] != wanted:
        return False
    point_id = _point_id(hub, row["point"])
    country = str(record.facility_id or "").split("-", 1)[0].upper()
    if point_id and "-" in str(record.facility_id) and country != point_id.split("-", 1)[0]:
        return False  # another country's point of the same name
    return (point_id is not None and point_id == str(record.facility_id).upper()) or (
        bool(record.facility_name) and _norm(record.facility_name) == _norm(row["point"]))


def _booking_payload(record, gas_days: list[date]) -> dict[str, Any]:
    factor = PER_DAY_MWH.get(record.quantity_unit) if record.quantity_basis == "per_day" \
        else None
    return {
        "booking_id": record.booking_id,
        "facility_kind": record.facility_kind,
        "facility_id": record.facility_id,
        "facility_name": record.facility_name or record.facility_id,
        "direction": record.direction,
        "book_id": record.book_id,
        "first_gas_day": record.first_gas_day.isoformat(),
        "last_gas_day": record.last_gas_day.isoformat(),
        # As booked, in the booking's own unit.
        "held": {"value": record.quantity, "unit": record.quantity_unit,
                 "basis": record.quantity_basis},
        "held_mwh": None if factor is None else round(record.quantity * factor, 1),
        "days": [day.isoformat() for day in gas_days
                 if record.first_gas_day <= day <= record.last_gas_day],
    }


def _shown_sum(hub: str, values: list[float]) -> float:
    """A sum of quantities as shown in the hub's unit (whole therms at NBP, else 0.1)."""

    total = sum(values)
    return round(total) if hub.upper() == "NBP" else round(total, 1)


def capacity_pairing(session, hub: str, rows: list[dict], bookings: list,
                     gas_days: list[date]) -> list[dict[str, Any]]:
    """Per booking that a flow at the hub runs on: the flows it carries (row keys), and per
    day the capacity held against the flows' quantity, both in the hub's desk unit, with the
    held quantity as booked."""

    from eurogas_nexus.application.gas_day import _terminal_ids, native_quantity

    terminal_ids = _terminal_ids(session)
    out = []
    for record in bookings:
        carried = [row for row in rows if row["whose"] == "desk"
                   and _pairs(record, hub, row, terminal_ids)]
        if not carried:
            continue
        item = _booking_payload(record, gas_days)
        item["rows"] = [row["key"] for row in carried]
        per_day = {}
        for day in gas_days:
            label = day.isoformat()
            if label not in item["days"]:
                continue
            cells = [row["days"][label]["quantity"] for row in carried if label in row["days"]]
            need = sum(abs(cell["mwh"]) for cell in cells)
            held = item["held_mwh"]
            # Needed is the sum of the cells as shown, in the hub's unit (review round 3, R2:
            # a cell read 21,058 th/d and capacity 21,056 "needed", each converted from a
            # differently rounded MWh figure).
            needed = native_quantity(hub, need, day)
            needed["value"] = _shown_sum(hub, [abs(cell["value"]) for cell in cells])
            held_q = None if held is None else native_quantity(hub, held, day)
            short = None
            if held_q is not None:
                short = native_quantity(hub, need - held, day)
                short["value"] = _shown_sum(hub, [needed["value"], -held_q["value"]])
            per_day[label] = {"needed": needed, "held": held_q, "short": short}
        item["per_day"] = per_day
        out.append(item)
    return out


def operations_timeline(session, caller, *, now: datetime, days: int = DEFAULT_DAYS,
                        inputs=None) -> dict[str, Any]:
    """The timeline payload for ``GET /api/desk/operations/timeline``."""

    from eurogas_nexus.application.gas_day import (
        GasDayView,
        gas_day_hours,
        gas_day_view,
        hub_payload,
        native_quantity,
    )
    from eurogas_nexus.application.gas_day_checklist import checklist
    from eurogas_nexus.domain.portfolio.gas_day_balance import IN
    from eurogas_quant.market.gas_day import gas_day_label

    days = max(TRACKED_DAYS, min(int(days), MAX_DAYS))
    today = date.fromisoformat(gas_day_label(now))
    gas_days = [today + timedelta(days=offset) for offset in range(days)]
    if inputs is None:
        from eurogas_nexus.application.position_inputs import ladder_inputs

        # Quantities only: the timeline never values a leg, so no marks are resolved.
        inputs = ladder_inputs(caller, today, today, gas_days[-1], prices=False)
    view = gas_day_view(session, caller, now=now, inputs=inputs, days=gas_days)
    tracked = GasDayView(
        scope=view.scope,
        days=gas_days[:TRACKED_DAYS],
        balances={day: view.balances[day] for day in gas_days[:TRACKED_DAYS]},
        book_names=view.book_names,
        contracts=view.contracts,
    )
    # Read once for every hub and day: the windows in force, each assumption set and
    # published cash-out (``hub_payload``'s memo), and the cut-offs the checklist reuses.
    memo: dict = {}
    summaries = {
        (hub, day): hub_payload(session, balance, day, now, view.book_names, memo=memo,
                                with_lines=False)
        for day in gas_days for hub, balance in view.balances[day].items()
    }
    steps = checklist(session, caller, now=now, view=tracked,
                      cutoffs_by={key: summary["cutoffs"] for key, summary in summaries.items()})
    # The checklist item behind a line on a tracked day: its nomination (or renomination), or
    # an LNG slot's send-out step.
    status_by: dict[tuple[str, str], dict[str, Any]] = {}
    other_steps: list[dict[str, Any]] = []
    for day in steps["days"]:
        for item in day["items"]:
            if item["step"] in SHEET_STEPS:
                status_by[(day["gas_day"], item["ref"])] = item
            else:
                other_steps.append({**item, "gas_day": day["gas_day"]})

    hubs: dict[str, dict[str, Any]] = {}
    for day in gas_days:
        label = day.isoformat()
        for hub, balance in view.balances[day].items():
            entry = _hub_entry(hubs, hub, day)
            summary = summaries[(hub, day)]
            entry["days"][label] = {
                "gas_day": label,
                "state": summary["state"],
                "band": summary["band"],
                "in": summary["in"],
                "out": summary["out"],
                "net": summary["net"],
                "cost_of_nothing": summary["cost_of_nothing"],
                "cutoffs": summary["cutoffs"],
                "delegated": summary["delegated"],
                "simulated": summary["simulated"],
                "lines": summary["line_count"],
            }
            for line in balance.lines:
                _place(entry, line, day, view.book_names, native_quantity, IN,
                       _status_of(status_by.get((label, line.ref))))
        # Gas that is not the desk's (an owner's cargo through a slot the desk runs as agent):
        # its own rows, outside the balance above and the instruction sheet.
        for line in view.owner_lines.get(day, []):
            entry = _hub_entry(hubs, line.hub.upper(), day)
            _place(entry, line, day, view.book_names, native_quantity, IN, None)

    bookings = _bookings(session, gas_days, now)
    out_hubs = []
    for hub in sorted(hubs, key=lambda name: (name.upper() != "NBP", name)):
        entry = hubs[hub]
        rows = sorted(entry["rows"].values(), key=lambda row: (
            ("entry", "send_out", "storage", "other", "trades").index(row["group"]),
            row["whose"] != "desk", row["direction"] != IN, row["label"], row["key"]))
        out_hubs.append({**entry, "rows": rows,
                         "days": [entry["days"][d.isoformat()] for d in gas_days
                                  if d.isoformat() in entry["days"]],
                         "capacity": capacity_pairing(session, hub, rows, bookings, gas_days)})
    paired = {item["booking_id"] for hub in out_hubs for item in hub["capacity"]}
    populated = any(hub["rows"] for hub in out_hubs)
    return {
        "as_of_utc": now.isoformat(),
        "scope": view.scope.payload(),
        "days": [
            {"gas_day": day.isoformat(),
             "which": "today" if offset == 0 else "tomorrow" if offset == 1 else "ahead",
             "hours": gas_day_hours(day),
             "tracked": offset < TRACKED_DAYS}
            for offset, day in enumerate(gas_days)
        ],
        "hubs": out_hubs,
        # Capacity held on the days read that no flow is linked to (by facility, hub and book).
        "unpaired_capacity": [_booking_payload(record, gas_days) for record in bookings
                              if record.booking_id not in paired],
        # Terminal steps and cargo windows that are not a quantity on the sheet.
        "steps": other_steps,
        "statuses": steps["statuses"],
        "populated": populated,
        "simulated": any(hub_row["simulated"] for hub in out_hubs for hub_row in hub["rows"]
                         if hub_row["whose"] == "desk"),
        "empty": None if populated else {
            "code": "no_flows",
            "reason": "No physical flow in the books you hold for these gas days",
            "action": "A supply contract, a won cargo, storage or the schedule fills this",
        },
        "execution": "none: the product prepares the instruction sheet; a person sends it",
    }
