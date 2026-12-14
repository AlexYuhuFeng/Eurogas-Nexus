"""Reads behind ``GET /api/news`` and ``GET /api/news/{item_id}`` (NEWS-1).

Items are public-source data, so every caller with read access sees every item. What an item
means for the book is not: matches to contracts, cargoes and nominations are computed only for
a caller who may read the portfolio, and only in the books that caller may see
(``security.portfolio_scope``). The list puts the items that touch the caller's book first
(``order=relevance``, the default), then the newest; ``order=time`` is newest first.

新闻读取：条目为公开来源数据；与账簿的关联仅对有组合读取权限的调用者、在其可见账簿内计算。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from eurogas_nexus.application.news_relevance import firm_exposures, matches, relevance_score
from eurogas_nexus.domain.news.categories import (
    CATEGORIES,
    OUTAGE_CATEGORIES,
    ItemEvidence,
    categorise,
)
from eurogas_nexus.domain.news.sources import NEWS_SOURCES_BY_ID, registry_rows
from eurogas_nexus.domain.news.tagging import EVENT_TYPES

MAX_LIMIT = 200
ORDERS = ("relevance", "time")
#: ``category=outage`` is the three outage categories together (a reader's "all outages").
CATEGORY_ALIASES = {"outage": OUTAGE_CATEGORIES}
#: How many stored items a list read considers before filtering by relevance.
SCAN = 2_000


class NewsQueryError(ValueError):
    """A filter that cannot be applied (``code`` and ``message`` for a 422)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class NewsFilters:
    hub: str | None = None
    country: str | None = None
    event_type: str | None = None
    #: Primary desk categories wanted (empty: all), aliases already expanded.
    categories: tuple[str, ...] = ()
    source_id: str | None = None
    since: datetime | None = None
    mine: bool = False
    order: str = "relevance"
    limit: int = 50


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    moment = _aware(value)
    return moment.isoformat() if moment else None


def parse_filters(*, hub: str | None, country: str | None, event_type: str | None,
                  source: str | None, since: str | None, mine: bool, order: str,
                  limit: int, category: Iterable[str] = ()) -> NewsFilters:
    """Validated filters, or :class:`NewsQueryError`."""

    wanted: list[str] = []
    for value in category:
        for name in str(value).split(","):
            name = name.strip()
            if not name:
                continue
            if name not in CATEGORIES and name not in CATEGORY_ALIASES:
                raise NewsQueryError(
                    "category_unknown",
                    f"category must be one of {', '.join((*CATEGORIES, *CATEGORY_ALIASES))}",
                )
            wanted.extend(CATEGORY_ALIASES.get(name, (name,)))

    if event_type and event_type not in EVENT_TYPES:
        raise NewsQueryError("type_unknown", f"type must be one of {', '.join(EVENT_TYPES)}")
    if source and source not in NEWS_SOURCES_BY_ID:
        raise NewsQueryError("source_unknown", f"source {source!r} is not in the registry")
    if order not in ORDERS:
        raise NewsQueryError("order_unknown", "order must be relevance or time")
    moment = None
    if since:
        try:
            moment = _aware(datetime.fromisoformat(since.replace("Z", "+00:00")))
        except ValueError as exc:
            raise NewsQueryError("since_invalid", "since must be an ISO 8601 instant") from exc
    return NewsFilters(
        hub=hub.strip().upper() if hub else None,
        country=country.strip().upper() if country else None,
        event_type=event_type or None,
        categories=tuple(dict.fromkeys(wanted)),
        source_id=source or None,
        since=moment,
        mine=mine,
        order=order,
        limit=max(1, min(MAX_LIMIT, limit)),
    )


def item_dict(row) -> dict[str, Any]:
    """A stored item as the API returns it."""

    source = NEWS_SOURCES_BY_ID.get(row.source_id)
    return {
        "item_id": row.item_id,
        "source_id": row.source_id,
        "source_title": source.title if source else row.source_id,
        "publisher": row.publisher,
        "url": row.url,
        "title": row.title,
        "summary": row.summary or "",
        "language": row.language,
        "published_at_utc": _iso(row.published_at_utc),
        "retrieved_at_utc": _iso(row.retrieved_at_utc),
        "content_sha256": row.content_sha256,
        "licence_note": row.licence_note,
        "event_types": list(row.event_types or []),
        "entities": list(row.entities or []),
        "hubs": list(row.hubs or []),
        "countries": list(row.countries or []),
        "capacity_change": bool(row.capacity_change),
        "linked_event_key": row.linked_event_key,
        "revision": int(row.revision or 1),
        "first_seen_at_utc": _iso(row.first_seen_at_utc),
    }


def _summarise_matches(found: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "score": relevance_score(found),
        "matches": len(found),
        "roles": sorted({m["role"] for m in found}),
        "reasons": [m["reason"] for m in found[:3]],
    }


@dataclass
class NewsPage:
    """The items a list read selects and the count per category under the other filters."""

    rows: list[dict[str, Any]]
    category_counts: dict[str, int] = field(default_factory=dict)


#: Message ids read per query when the REMIT messages behind items are looked up.
_REMIT_CHUNK = 500
_FOREVER = datetime(1970, 1, 1, tzinfo=UTC)


def remit_states(session, message_ids: Iterable[str], *, now: datetime
                 ) -> dict[str, dict[str, Any]]:
    """For each held REMIT message its own stated type and its outage state.

    ``{message_id: {"type": "planned" | "unplanned" | "", "outage": {...} | None}}`` from the
    latest version of the message. The status, window and capacity are the ones
    ``GET /api/physical/outages`` computes (``outage_view``), not recomputed here; a message the
    latest version of which says the event is over (``inactive``) or was withdrawn
    (``dismissed``) has no outage row there, so its status is stated from that field.
    """

    from eurogas_nexus.db.models import RemitUmmRecord
    from eurogas_nexus.domain.observations.remit_umm import UmmMessage, outage_view

    ids = sorted({str(i) for i in message_ids if i})
    fields = UmmMessage.__dataclass_fields__
    latest: dict[str, Any] = {}
    for start in range(0, len(ids), _REMIT_CHUNK):
        chunk = ids[start:start + _REMIT_CHUNK]
        for record in session.query(RemitUmmRecord).filter(
                RemitUmmRecord.message_id.in_(chunk)):
            held = latest.get(record.message_id)
            if held is None or (record.version, _aware(record.published_at_utc)) > (
                    held.version, _aware(held.published_at_utc)):
                latest[record.message_id] = record
    messages = [
        UmmMessage(**{name: _aware(getattr(record, name)) if name.endswith("_utc")
                      else getattr(record, name) for name in fields})
        for record in latest.values()
    ]
    views = {str(row["event_id"]): row for row in outage_view(
        messages, now=now, horizon_days=36_500, ended_since=_FOREVER)}
    out: dict[str, dict[str, Any]] = {}
    for message_id, record in latest.items():
        row = views.get(message_id)
        if row is not None:
            outage: dict[str, Any] | None = {
                key: row.get(key) for key in (
                    "status", "start_utc", "end_utc", "event_type", "asset_type", "unit",
                    "technical_capacity", "unavailable_capacity", "unavailable_gwh_d",
                    "unavailable_mcm_d", "daily_basis")
            }
        else:
            stated = str(record.event_status or "").lower()
            outage = {
                "status": "withdrawn" if stated == "dismissed" else "ended",
                "start_utc": _iso(record.event_start_utc), "end_utc": _iso(record.event_stop_utc),
                "event_type": record.unavailability_type or "unspecified",
                "asset_type": record.asset_type, "unit": record.unit,
                "technical_capacity": record.technical_capacity,
                "unavailable_capacity": record.unavailable_capacity,
                "unavailable_gwh_d": record.unavailable_gwh_d,
                "unavailable_mcm_d": record.unavailable_mcm_d, "daily_basis": None,
            }
        out[message_id] = {"type": str(record.unavailability_type or "").lower(),
                           "outage": outage}
    return out


def _outage_message_id(item: dict[str, Any]) -> str | None:
    """The REMIT message an item is, or is linked to (``linked_event_key`` ``outage:<id>``)."""

    key = item.get("linked_event_key") or ""
    return key.split(":", 1)[1] if key.startswith("outage:") else None


def add_categories(items: list[dict[str, Any]], states: dict[str, dict[str, Any]]) -> None:
    """Give each item dict its desk category, secondary ones, evidence and outage state."""

    for item in items:
        source = NEWS_SOURCES_BY_ID.get(item["source_id"])
        kind = source.kind if source else ""
        message_id = _outage_message_id(item)
        state = states.get(message_id) if message_id else None
        remit_type = None
        if kind == "remit_held":
            # The message's own field; a message no longer held states nothing.
            remit_type = state["type"] if state else ""
        result = categorise(ItemEvidence(
            source_kind=kind, title=item["title"], summary=item["summary"],
            event_types=tuple(item["event_types"]),
            entity_kinds=tuple(e.get("kind", "") for e in item["entities"]),
            remit_type=remit_type,
        ))
        item.update(result.as_dict())
        item["outage"] = state["outage"] if state else None


def _states_for(session, rows: list[dict[str, Any]], *, now: datetime) -> dict[str, dict]:
    ids = {mid for item in rows if (mid := _outage_message_id(item))}
    return remit_states(session, ids, now=now) if ids else {}


def list_page(session, filters: NewsFilters, *, book_allowed: bool,
              visible_books: set[str] | None, now: datetime) -> NewsPage:
    """The items the filters select (each with what it touches in the caller's book and its
    desk category), and the number per category under every filter except the category."""

    from eurogas_nexus.db.models import NewsItemRecord

    query = session.query(NewsItemRecord)
    if filters.source_id:
        query = query.filter(NewsItemRecord.source_id == filters.source_id)
    if filters.since is not None:
        naive = session.get_bind().dialect.name == "sqlite"
        since = filters.since.replace(tzinfo=None) if naive else filters.since
        query = query.filter(NewsItemRecord.first_seen_at_utc >= since)
    rows = query.order_by(NewsItemRecord.first_seen_at_utc.desc()).limit(SCAN).all()
    exposures = firm_exposures(session, now=now) if book_allowed else []
    out = []
    for row in rows:
        if filters.hub and filters.hub not in (row.hubs or []):
            continue
        if filters.country and filters.country not in (row.countries or []):
            continue
        if filters.event_type and filters.event_type not in (row.event_types or []):
            continue
        item = item_dict(row)
        found = matches(item, exposures, visible_books) if book_allowed else []
        if filters.mine and not found:
            continue
        item["relevance"] = _summarise_matches(found)
        item["book_hidden"] = not book_allowed
        out.append(item)

    add_categories(out, _states_for(session, out, now=now))
    counts = dict.fromkeys(CATEGORIES, 0)
    for item in out:
        counts[item["category"]] += 1
    if filters.categories:
        out = [item for item in out if item["category"] in filters.categories]

    def newest(item: dict[str, Any]) -> str:
        return item["published_at_utc"] or item["first_seen_at_utc"] or ""

    out.sort(key=newest, reverse=True)
    if filters.order == "relevance":
        out.sort(key=lambda item: -item["relevance"]["score"])
    return NewsPage(out[: filters.limit], counts)


def list_items(session, filters: NewsFilters, *, book_allowed: bool,
               visible_books: set[str] | None, now: datetime) -> list[dict[str, Any]]:
    """The items the filters select, each with what it touches in the caller's book."""

    return list_page(session, filters, book_allowed=book_allowed, visible_books=visible_books,
                     now=now).rows


def item_detail(session, item_id: str, *, book_allowed: bool,
                visible_books: set[str] | None, now: datetime) -> dict[str, Any] | None:
    """One item with its source and terms, the book it touches, related items and the rule
    note with its citations; ``None`` when there is no such item."""

    from eurogas_nexus.application.news_note import assemble, build_evidence, related_items
    from eurogas_nexus.db.models import NewsItemRecord

    row = session.get(NewsItemRecord, item_id)
    if row is None:
        return None
    item = item_dict(row)
    add_categories([item], _states_for(session, [item], now=now))
    exposures = firm_exposures(session, now=now) if book_allowed else []
    found = matches(item, exposures, visible_books) if book_allowed else []
    evidence = build_evidence(session, item, found, row)
    source = next((r for r in registry_rows() if r["source_id"] == row.source_id), None)
    item.update(
        {
            "source": source,
            "relevance": _summarise_matches(found),
            "linked_exposures": found,
            "book_hidden": not book_allowed,
            "related": [
                {"item_id": other.item_id, "title": other.title, "publisher": other.publisher,
                 "published_at_utc": _iso(other.published_at_utc), "url": other.url}
                for other in related_items(session, row)
            ],
            "note": assemble(item, found, evidence, ai=None, prompt_version="",
                             language="en"),
        }
    )
    return item


def sources_state(session) -> list[dict[str, Any]]:
    """The registry rows with each source's last poll."""

    from eurogas_nexus.db.models import NewsSourcePollRecord

    polls = {row.source_id: row for row in session.query(NewsSourcePollRecord).all()}
    out = []
    for row in registry_rows():
        poll = polls.get(str(row["source_id"]))
        row = dict(row)
        row["last_poll"] = None if poll is None else {
            "at_utc": _iso(poll.last_polled_at_utc),
            "status": poll.last_status,
            "detail": poll.last_detail,
            "last_success_at_utc": _iso(poll.last_success_at_utc),
            "items_seen": poll.items_seen,
            "items_new": poll.items_new,
        }
        out.append(row)
    return out


__all__ = [
    "MAX_LIMIT",
    "NewsFilters",
    "NewsPage",
    "NewsQueryError",
    "add_categories",
    "item_detail",
    "item_dict",
    "list_items",
    "list_page",
    "parse_filters",
    "remit_states",
    "sources_state",
]
