"""Read an RSS 2.0 or Atom feed into entries, safely and without a third-party parser.

The feed is untrusted text from the network, so before parsing: it must be at most
:data:`MAX_FEED_BYTES`, and a document type declaration or an entity declaration refuses it
whole (no entity expansion, no external entity). Markup inside a title or summary is removed
and the text is shortened to :data:`MAX_SUMMARY_CHARS`; a link must be ``http(s)``. Nothing
here fetches anything.

Three things real feeds do that the formats do not promise, each read live before it was
handled here (``docs/integration/NEWS_SOURCE_REGISTRY.md``):

* an RSS item dated only by an Atom ``updated`` element (Council of the EU);
* an item with no ``guid`` whose link is the same for every release of a report (EIA "What's
  New"), which the caller tells apart by link and day (``FeedEntry.published_at_utc``);
* a link that is the item's title anchor, percent-encoded, with the date in a ``time``
  element or as ``MM/DD/YYYY - HH:MM`` (ACER): the anchor's ``href`` is the link, resolved on
  the feed's ``xml:base`` or its channel link.

An entry's ``category`` elements are kept as written, so a source can keep only its topics.

RSS/Atom 订阅解析：拒绝 DOCTYPE/实体声明，去除标记，截断摘要，链接必须为 http(s)。
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET  # noqa: S405 - DOCTYPE and ENTITY are refused before parse
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import unquote, urljoin

MAX_FEED_BYTES = 2_000_000
MAX_ENTRIES = 200
MAX_TITLE_CHARS = 400
MAX_SUMMARY_CHARS = 1_200
MAX_CATEGORIES = 20
MAX_CATEGORY_CHARS = 80

_ATOM = "{http://www.w3.org/2005/Atom}"
_DC = "{http://purl.org/dc/elements/1.1/}"
_TAG = re.compile(r"<[^>]{0,2000}>")
_CODE = re.compile(r"<(script|style)\b[^>]{0,2000}>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_SPACE = re.compile(r"\s+")
_XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
#: A link value that is an anchor element (as text, percent-encoded or not): its ``href``.
_ANCHOR_HREF = re.compile(r"<a\s[^>]{0,400}?href\s*=\s*[\"']([^\"'<>\s]{1,600})[\"']",
                          re.IGNORECASE)
_TIME_ATTRIBUTE = re.compile(r"datetime\s*=\s*[\"']([^\"']{1,40})[\"']", re.IGNORECASE)
#: ``10/21/2026 - 08:50``, with or without a weekday in front: month, day, year, hour, minute.
_SLASH_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})\s*-\s*(\d{1,2}):(\d{2})")


class FeedError(ValueError):
    """The document cannot be read as a feed (names why)."""


@dataclass(frozen=True, slots=True)
class FeedEntry:
    """One entry as the feed states it."""

    guid: str
    title: str
    url: str
    summary: str
    published_at_utc: datetime | None
    language: str | None
    #: The entry's own ``category`` values, as the feed writes them.
    categories: tuple[str, ...] = ()


def plain_text(value: str | None, limit: int) -> str:
    """Markup removed (scripts and styles with their content), entities decoded, white space
    collapsed, at most ``limit`` characters. Markup that decoding reveals is removed too."""

    text = html.unescape(_TAG.sub(" ", _CODE.sub(" ", value or "")))
    text = _SPACE.sub(" ", _TAG.sub(" ", _CODE.sub(" ", text))).strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut + "…"


def _when(value: str | None) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            moment = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _link(value: str | None, base: str = "") -> str:
    """The ``http(s)`` address in ``value``, or ``""``.

    A value that is an anchor element written as text (ACER's feed gives
    ``<base>/%3Ca%20href%3D%22/news/...%22...``) yields the anchor's ``href``, resolved on
    ``base``; the result must itself be a plain ``http(s)`` address.
    """

    text = (value or "").strip()
    anchor = _ANCHOR_HREF.search(unquote(text))
    if anchor:
        text = urljoin(base, html.unescape(anchor.group(1))) if base else anchor.group(1)
    return text if re.match(r"^https?://[^\s<>\"]+$", text) else ""


def _slash_date(value: str | None) -> datetime | None:
    """``MM/DD/YYYY - HH:MM`` read as UTC (the feed states no zone), or ``None``."""

    match = _SLASH_DATE.search(value or "")
    if not match:
        return None
    month, day, year, hour, minute = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day, hour, minute, tzinfo=UTC)
    except ValueError:
        return None


def _time_element(node: ET.Element | None) -> datetime | None:
    """The ``datetime`` of a ``time`` element inside ``node``, as an element or as text."""

    if node is None:
        return None
    for child in node.iter():
        if child.tag.rsplit("}", 1)[-1] == "time" and child.get("datetime"):
            return _when(child.get("datetime"))
    match = _TIME_ATTRIBUTE.search(html.unescape(_text(node)))
    return _when(match.group(1)) if match else None


def _categories(values: list[str]) -> tuple[str, ...]:
    kept: list[str] = []
    for value in values:
        text = plain_text(value, MAX_CATEGORY_CHARS)
        if text and text not in kept:
            kept.append(text)
    return tuple(kept[:MAX_CATEGORIES])


def _text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return "".join(node.itertext())


def parse_feed(document: bytes | str) -> tuple[str, list[FeedEntry]]:
    """``(feed language or "", entries)`` of an RSS 2.0 or Atom document.

    Raises:
        FeedError: too large, a DOCTYPE or ENTITY declaration, not XML, or neither format.
    """

    raw = document.encode("utf-8") if isinstance(document, str) else document
    if len(raw) > MAX_FEED_BYTES:
        raise FeedError(f"feed larger than {MAX_FEED_BYTES} bytes")
    head = raw[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in raw.upper():
        raise FeedError("a feed with a DOCTYPE or ENTITY declaration is refused")
    try:
        root = ET.fromstring(raw)  # noqa: S314 - declarations refused above
    except ET.ParseError as exc:
        raise FeedError(f"not well-formed XML: {exc}") from exc
    entries: list[FeedEntry] = []
    if root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise FeedError("RSS without a channel")
        language = _text(channel.find("language")).strip()
        base = (root.get(_XML_BASE) or _text(channel.find("link"))).strip()
        for item in channel.findall("item")[:MAX_ENTRIES]:
            raw_link = _text(item.find("link"))
            url = _link(raw_link, base)
            raw_guid = _text(item.find("guid")).strip()
            # A guid that repeats an anchor-shaped link is that link, read the same way.
            guid = url if not raw_guid or raw_guid == raw_link.strip() else raw_guid
            pub_date = _text(item.find("pubDate"))
            published = (
                _when(pub_date)
                or _when(_text(item.find(f"{_DC}date")))
                or _when(_text(item.find(f"{_ATOM}updated")))
                or _when(_text(item.find(f"{_ATOM}published")))
                or _time_element(item.find(f"{_DC}creator"))
                or _slash_date(pub_date)
            )
            entries.append(
                FeedEntry(
                    guid=guid[:400],
                    title=plain_text(_text(item.find("title")), MAX_TITLE_CHARS),
                    url=url,
                    summary=plain_text(_text(item.find("description")), MAX_SUMMARY_CHARS),
                    published_at_utc=published,
                    language=language or None,
                    categories=_categories([_text(c) for c in item.findall("category")]),
                )
            )
        return language, entries
    if root.tag == f"{_ATOM}feed":
        language = root.get("{http://www.w3.org/XML/1998/namespace}lang", "")
        for item in root.findall(f"{_ATOM}entry")[:MAX_ENTRIES]:
            url = ""
            for link in item.findall(f"{_ATOM}link"):
                if link.get("rel", "alternate") == "alternate":
                    url = _link(link.get("href"))
                    break
            guid = _text(item.find(f"{_ATOM}id")).strip() or url
            summary = _text(item.find(f"{_ATOM}summary")) or _text(item.find(f"{_ATOM}content"))
            entries.append(
                FeedEntry(
                    guid=guid[:400],
                    title=plain_text(_text(item.find(f"{_ATOM}title")), MAX_TITLE_CHARS),
                    url=url,
                    summary=plain_text(summary, MAX_SUMMARY_CHARS),
                    published_at_utc=_when(
                        _text(item.find(f"{_ATOM}published"))
                        or _text(item.find(f"{_ATOM}updated"))
                    ),
                    language=language or None,
                    categories=_categories(
                        [c.get("label") or c.get("term") or ""
                         for c in item.findall(f"{_ATOM}category")]
                    ),
                )
            )
        return language, entries
    raise FeedError(f"neither RSS 2.0 nor Atom (root {root.tag!r})")


__all__ = [
    "MAX_ENTRIES",
    "MAX_FEED_BYTES",
    "MAX_SUMMARY_CHARS",
    "MAX_TITLE_CHARS",
    "FeedEntry",
    "FeedError",
    "parse_feed",
    "plain_text",
]
