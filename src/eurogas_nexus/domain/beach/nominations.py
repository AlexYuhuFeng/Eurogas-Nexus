"""When an instruction to the scheduling agent was sent, against the times that bind it.

An instruction for gas day D carries two times: when a person recorded it in the product
(``recorded_at_utc``) and when it was actually sent (``sent_at_utc``, as stated). Only the
sent time shows whether it went out in time, so the deadlines are read against it; where it
was not stated, the recorded time stands in and the reading says so.

The times, local to the entry point's system (``BeachSupplyTerms.nomination_times``):

- **the scheduling agent's cut-off** for the desk's instruction, where the contract states one;
- **the TSO's nomination deadline** for D on D-1: GB 14:30 UK time (UNC TPD Section C 1.2,
  "Input Nomination Time"); continental 14:00 CET/CEST, which is 13:00 UTC in winter and 12:00
  UTC in summer (Regulation (EU) 312/2014 Art. 14(1), at interconnection points; elsewhere the
  national rule, Art. 18);
- **the last renomination** for D, within gas day D: GB 03:00 (UNC TPD Section C 4.1.3(b));
  continental three hours before the end of D, 03:00 (Art. 15(1)).

An instruction sent after the nomination deadline and before renominations close can only
reach the TSO as a renomination; after that it is too late for D. What reaches the TSO is the
scheduling agent's submission: the agent's own confirmation (and the TSO's) is the proof of
what was nominated, and this reading is the desk's side of it.

指示发送时间与截止时间：记录时间与实际发送时间分开保存，截止判断依据实际发送时间。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from eurogas_nexus.domain.beach.terms import BeachSupplyTerms

#: The local hour a gas day starts in each system (GB 05:00 UK time, the continent 06:00 CET).
GAS_DAY_START = {"GB": time(5, 0), "continental": time(6, 0)}


def _local(day: date, at: time, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, at, tzinfo=zone)


def _moment(value: datetime) -> dict[str, str]:
    return {"local": value.isoformat(), "utc": value.astimezone(UTC).isoformat(),
            "zone_abbreviation": value.tzname() or ""}


def deadlines(terms: BeachSupplyTerms, day: date) -> dict[str, Any]:
    """The instruction cut-off (if stated), nomination deadline and last renomination for D."""

    zone = ZoneInfo(terms.zone)
    instruction_by, deadline_at, renominations_until, source = terms.nomination_times()
    stated = terms.nominations
    before = stated.deadline_days_before if stated else 1
    deadline = _local(day - timedelta(days=before), deadline_at, zone)
    start = GAS_DAY_START[terms.entry_point.system]
    renomination_day = day + timedelta(days=1) if renominations_until < start else day
    renominations = _local(renomination_day, renominations_until, zone)
    out: dict[str, Any] = {
        "zone": terms.zone,
        "nomination_deadline": _moment(deadline),
        "renominations_close": _moment(renominations),
        "source": source,
        "instruction_cut_off": None,
    }
    if instruction_by is not None:
        cut_before = stated.instruction_days_before if stated else 1
        out["instruction_cut_off"] = _moment(
            _local(day - timedelta(days=cut_before), instruction_by, zone))
    return out


def timing(terms: BeachSupplyTerms, day: date, *, sent_at: datetime | None,
           recorded_at: datetime) -> dict[str, Any]:
    """Where the instruction's sent time falls against the day's deadlines."""

    times = deadlines(terms, day)
    stated = sent_at is not None
    moment = (sent_at if stated else recorded_at)
    moment = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    deadline = datetime.fromisoformat(times["nomination_deadline"]["utc"])
    renominations = datetime.fromisoformat(times["renominations_close"]["utc"])
    if moment <= deadline:
        reading = "before_nomination_deadline"
        words = "sent before the TSO's nomination deadline"
    elif moment <= renominations:
        reading = "renomination_window"
        words = ("sent after the nomination deadline: it reaches the TSO only as a "
                 "renomination")
    else:
        reading = "after_renominations_close"
        words = "sent after renominations for the day closed"
    cut_off = times["instruction_cut_off"]
    if cut_off is not None and reading == "before_nomination_deadline":
        if moment > datetime.fromisoformat(cut_off["utc"]):
            reading = "after_agent_cut_off"
            words = ("sent after the scheduling agent's cut-off, before the TSO's nomination "
                     "deadline")
    if not stated:
        words += "; the sent time was not stated, so the recorded time is used"
    return {**times, "read_against": "sent_at" if stated else "recorded_at",
            "reading": reading, "words": words}


__all__ = ["GAS_DAY_START", "deadlines", "timing"]
