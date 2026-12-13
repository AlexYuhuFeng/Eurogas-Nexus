"""Read Gassco's web feed of aggregated exit nominations for the current gas day.

The feed (https://umm.gassco.no/realTimeAtom.xml, read without a password) is an Atom
document, "Real-time nomination information at umm.gassco.no". Each entry is one exit point
of the Norwegian shelf: the title is ``Exit Nomination <point> (<unit>)``, the content is
the figure and ``updated`` is when Gassco published it. One entry, ``Sum Exit Nominations
NCS``, is Gassco's own total. This is the layout the address answered on 2026-12-10.

The feed does not state the gas day. Gassco's site heads the same figures "Aggregated daily
nominations for gasday <date>", and the Norwegian gas day runs from 06:00 local time, so the
gas day is taken from the entry's publication time in Europe/Oslo, less six hours.

The parser is the standard library's after refusing any DOCTYPE or ENTITY declaration; the
size is bounded. An entry that does not read as a nomination is counted, not guessed at.

读取 Gassco 当前气日各出口点汇总提名量（nomination）的 Atom 订阅源；气日按挪威当地时间
06:00 起算，由条目发布时间推得。
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

MAX_FEED_BYTES = 1_000_000
MAX_ENTRIES = 500
GAS_DAY_ZONE = ZoneInfo("Europe/Oslo")
GAS_DAY_START_HOUR = 6
_TITLE = re.compile(r"^Exit Nomination (?P<point>\S.{0,94}?) \((?P<unit>[A-Za-z0-9/]{1,16})\)$")
_FIGURE = re.compile(r"^\d{1,9}(\.\d{1,6})?$")


class ExitNomination(NamedTuple):
    """One published figure: an exit point (or Gassco's total) for one gas day."""

    gas_day: date
    exit_point: str
    is_total: bool
    nomination: float
    value_text: str
    unit: str
    published_at_utc: datetime


class NominationsFeedScan(NamedTuple):
    """What one feed held: its nominations, its entries, and the entries not read."""

    nominations: list[ExitNomination]
    entries: int
    unread_entries: int


class NominationsFeedError(ValueError):
    """The document cannot be read as Gassco's nominations feed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def gas_day_of(instant: datetime) -> date:
    """The Norwegian gas day an instant falls in (06:00 to 06:00 local time)."""

    local = instant.astimezone(GAS_DAY_ZONE)
    return (local - timedelta(hours=GAS_DAY_START_HOUR)).date()


def _local(tag: object) -> str:
    return str(tag).rpartition("}")[2] if isinstance(tag, str) else ""


def _child_text(entry: ET.Element, name: str) -> str:
    for child in entry:
        if _local(child.tag) == name:
            return "".join(child.itertext()).strip()
    return ""


def _instant(text: str) -> datetime | None:
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value.astimezone(UTC) if value.tzinfo is not None else None


def _nomination(entry: ET.Element) -> ExitNomination | None:
    title = _TITLE.match(" ".join(_child_text(entry, "title").split()))
    figure = _child_text(entry, "content")
    published = _instant(_child_text(entry, "updated"))
    if title is None or published is None or not _FIGURE.match(figure):
        return None
    value = float(figure)
    if not math.isfinite(value):
        return None
    point = title["point"].strip()
    return ExitNomination(
        gas_day=gas_day_of(published),
        exit_point=point,
        is_total=point.lower().startswith("sum "),
        nomination=value,
        value_text=figure,
        unit=title["unit"],
        published_at_utc=published,
    )


def scan_nominations_feed(document: bytes) -> NominationsFeedScan:
    """The nominations in a feed document, newest figure per exit point and gas day."""

    if len(document) > MAX_FEED_BYTES:
        raise NominationsFeedError("nominations_feed_too_large",
                                   f"feed is larger than {MAX_FEED_BYTES} bytes")
    upper = document.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise NominationsFeedError("nominations_feed_declaration_refused",
                                   "a feed with a DOCTYPE or ENTITY declaration is refused")
    try:
        root = ET.fromstring(document)  # noqa: S314 - declarations refused above
    except ET.ParseError as exc:
        raise NominationsFeedError("nominations_feed_not_xml",
                                   f"feed is not well-formed XML: {exc}") from exc
    if _local(root.tag) != "feed":
        raise NominationsFeedError("nominations_feed_not_a_feed",
                                   f"document root is <{_local(root.tag)}>, not an Atom feed")
    entries = [node for node in root if _local(node.tag) == "entry"]
    if len(entries) > MAX_ENTRIES:
        raise NominationsFeedError("nominations_feed_too_large",
                                   f"feed has more than {MAX_ENTRIES} entries")
    latest: dict[tuple[date, str], ExitNomination] = {}
    unread = 0
    for entry in entries:
        nomination = _nomination(entry)
        if nomination is None:
            unread += 1
            continue
        key = (nomination.gas_day, nomination.exit_point)
        held = latest.get(key)
        if held is None or nomination.published_at_utc > held.published_at_utc:
            latest[key] = nomination
    return NominationsFeedScan(list(latest.values()), len(entries), unread)
