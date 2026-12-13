"""Read an inside-information platform's web feed of gas UMMs in ACER's format.

ACER's Manual of Procedures on data reporting (Annex VII, and the "Guidance on the
implementation of web feeds for Inside Information Platforms") has every platform publish its
urgent market messages as an RSS 2.0 or Atom feed read without a password: each ``item``
(RSS, in ``description``) or ``entry`` (Atom, in ``summary``) carries one XML document in
CDATA, ``REMITUrgentMarketMessages``, holding one or more ``UMM`` elements in ACER's fields
(``messageId``, ``event`` with status, type, start and stop, ``unavailabilityType``,
``publicationDateTime``, ``capacity`` with the unit and the unavailable, available and
technical figures, ``unavailabilityReason``, ``remarks``, ``balancingZone``,
``affectedAsset``, ``marketParticipant``). Gassco's publication principles name this feed
for its messages; its address (https://umm.gassco.no/atom.xml) answered an Atom feed with
no entry when read on 2026-12-10, so the layout of a Gassco entry is ACER's as published,
not one seen live.

This module turns such a feed into the ACER field names the REMIT importer reads
(``domain/observations/remit_umm.parse_umm_export``), so a feed message is normalised by the
same code as an exported one. Elements are read by their local name, whatever namespace
prefix the platform uses; a feed whose entries carry the fields as plain child elements is
read the same way. The ``messageId`` ends in ``_<version>`` and a short identifier is padded
with underscores to ACER's length (``2026-259_________________006``): the message is the
part before, without the padding, and the version the number.

The parser is the standard library's after refusing any DOCTYPE or ENTITY declaration, in
the feed and in each embedded document; sizes are bounded.

读取内幕信息平台按 ACER 格式发布的天然气 UMM 订阅源（RSS/Atom，CDATA 内嵌 XML），
转换为 REMIT 导入器使用的 ACER 字段名。
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

MAX_FEED_BYTES = 8_000_000
MAX_ENTRIES = 5_000
#: Elements of a feed entry that may carry the UMM document.
_CARRIERS = ("summary", "description", "content", "encoded")
_GROUPS = ("event", "capacity")
_FEED_ROOTS = {"feed", "rss", "RDF", "REMITUrgentMarketMessages"}


class UmmFeedScan(NamedTuple):
    """What one feed held: its UMMs, its entries, and the entries no UMM was read from."""

    messages: list[dict[str, Any]]
    entries: int
    unread_entries: int


class UmmFeedError(ValueError):
    """The feed cannot be read as ACER-format UMMs."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _local(tag: object) -> str:
    return str(tag).rpartition("}")[2] if isinstance(tag, str) else ""


def _parse(raw: bytes, what: str) -> ET.Element:
    upper = raw.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise UmmFeedError("umm_feed_declaration_refused",
                           f"{what} with a DOCTYPE or ENTITY declaration is refused")
    try:
        return ET.fromstring(raw)  # noqa: S314 - declarations refused above
    except ET.ParseError as exc:
        raise UmmFeedError("umm_feed_not_xml", f"{what} is not well-formed XML: {exc}") from exc


def _text(element: ET.Element) -> str:
    return "".join(element.itertext()).strip()


def _tree(element: ET.Element) -> Any:
    """An element as text, or a mapping of its children by local name (repeats as lists)."""

    children = [child for child in element if _local(child.tag)]
    if not children:
        return _text(element)
    found: dict[str, Any] = {}
    for child in children:
        name, value = _local(child.tag), _tree(child)
        if name in found:
            held = found[name]
            found[name] = [*held, value] if isinstance(held, list) else [held, value]
        else:
            found[name] = value
    return found


def _umm_elements(root: ET.Element) -> list[ET.Element]:
    return [node for node in root.iter() if _local(node.tag) == "UMM"]


def _embedded(text: str) -> list[ET.Element]:
    """The ``UMM`` elements of an XML document carried as text (CDATA or escaped)."""

    candidate = text.strip()
    if "<" not in candidate and "&lt;" in candidate:
        candidate = html.unescape(candidate)
    start = candidate.find("<")
    if start < 0 or "UMM" not in candidate:
        return []
    return _umm_elements(_parse(candidate[start:].encode("utf-8"), "an embedded UMM document"))


def _link(entry: ET.Element) -> str:
    for child in entry:
        if _local(child.tag) != "link":
            continue
        value = (child.get("href") or _text(child)).strip()
        if re.match(r"^https://[^\s<>\"]+$", value):
            return value
    return ""


def scan_umm_feed(document: bytes | str) -> UmmFeedScan:
    """Every UMM in an RSS or Atom feed, as nested mappings by ACER element name.

    Each mapping also carries ``_link`` (the entry's own https link, or ""). An empty feed
    is a normal answer (a platform lists only its recent publications). ``unread_entries``
    counts entries that carried no UMM this reader recognises, so a caller can refuse to
    pass a feed off as read when its layout is not the one described above.

    Raises:
        UmmFeedError: too large, a DOCTYPE or ENTITY declaration, not XML, or not a feed
        (for example a page of terms answered in the feed's place).
    """

    raw = document.encode("utf-8") if isinstance(document, str) else document
    if len(raw) > MAX_FEED_BYTES:
        raise UmmFeedError("umm_feed_too_large", f"feed larger than {MAX_FEED_BYTES} bytes")
    root = _parse(raw, "the feed")
    if _local(root.tag) not in _FEED_ROOTS:
        raise UmmFeedError("umm_feed_not_a_feed",
                           f"the document is a <{_local(root.tag)}>, not an RSS or Atom feed")
    entries = [node for node in root.iter() if _local(node.tag) in {"entry", "item"}]
    found: list[dict[str, Any]] = []
    unread = 0
    for entry in entries[:MAX_ENTRIES]:
        link = _link(entry)
        elements = _umm_elements(entry)
        if not elements:
            for child in entry:
                if _local(child.tag) in _CARRIERS:
                    elements.extend(_embedded(child.text or ""))
        if not elements and any(_local(child.tag) == "messageId" for child in entry):
            elements = [entry]
        values = [value for value in map(_tree, elements) if isinstance(value, Mapping)]
        if not values:
            unread += 1
        found.extend({**value, "_link": link} for value in values)
    if not entries:
        # A bare REMITUrgentMarketMessages document (a saved file) reads the same way.
        found.extend({**value, "_link": ""} for value in map(_tree, _umm_elements(root))
                     if isinstance(value, Mapping))
    return UmmFeedScan(found, len(entries), unread)


def read_umm_feed(document: bytes | str) -> list[dict[str, Any]]:
    """The UMMs of :func:`scan_umm_feed`."""

    return scan_umm_feed(document).messages


def split_message_id(message_id: str) -> tuple[str, int]:
    """``(message, version)`` of ACER's ``<identifier>_<version>``, padding removed."""

    base, separator, suffix = message_id.strip().rpartition("_")
    if separator and suffix.isdigit() and base.rstrip("_"):
        return base.rstrip("_"), int(suffix)
    return message_id.strip().rstrip("_"), 1


def asset_type_for(event_type: str) -> str:
    """The importer's asset type for ACER's type of event (``Offshore pipeline ...``)."""

    text = event_type.casefold()
    for words, kind in (
        (("regasification", "lng"), "lng"),
        (("storage", "injection", "withdrawal"), "storage"),
        (("production", "treatment", "processing"), "production"),
        (("pipeline", "compressor", "transmission"), "transmission"),
        (("consumption",), "consumption"),
    ):
        if any(word in text for word in words):
            return kind
    return "other"


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _named(value: Any, *keys: str) -> str:
    """A name out of ``{name, eic}``, a list of such, or plain text."""

    if isinstance(value, list):
        return ", ".join(text for text in (_named(item, *keys) for item in value) if text)
    if isinstance(value, Mapping):
        for key in keys:
            if value.get(key):
                return str(_first(value[key])).strip()
        return ""
    return str(value or "").strip()


def acer_fields(umm: Mapping[str, Any]) -> dict[str, Any] | None:
    """One feed UMM as the ACER field names the importer reads; None without an identifier."""

    flat: dict[str, Any] = {}
    for key, value in umm.items():
        if key in _GROUPS and isinstance(value, Mapping):
            flat.update(value)
        else:
            flat[key] = value
    message_id, version = split_message_id(str(_first(flat.get("messageId")) or ""))
    if not message_id:
        return None
    event_type = str(_first(flat.get("eventType")) or "").strip()
    reason = str(_first(flat.get("unavailabilityReason")) or "").strip()
    asset = flat.get("affectedAsset")
    return {
        "messageId": message_id,
        "version": version,
        "publicationDateTime": _first(flat.get("publicationDateTime")),
        "eventStatus": _first(flat.get("eventStatus")),
        "unavailabilityType": _first(flat.get("unavailabilityType")),
        "eventStart": _first(flat.get("eventStart")),
        "eventStop": _first(flat.get("eventStop")) or None,
        "affectedAssetName": _named(asset, "name"),
        "affectedAssetEic": _named(asset, "eic", "eicCode", "code"),
        "affectedAssetType": asset_type_for(event_type),
        "balancingZone": _named(flat.get("balancingZone"), "eic", "code", "name"),
        "direction": _first(flat.get("direction")),
        "unitMeasure": _first(flat.get("unitMeasure")),
        "technicalCapacity": _first(flat.get("technicalCapacity")
                                    or flat.get("installedCapacity")),
        "availableCapacity": _first(flat.get("availableCapacity")),
        "unavailableCapacity": _first(flat.get("unavailableCapacity")),
        "unavailabilityReason": " - ".join(text for text in (event_type, reason) if text),
        "marketParticipant": _named(flat.get("marketParticipant"), "name", "eic", "ace"),
        "remarks": _first(flat.get("remarks")),
    }


def acer_messages(umms: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each message and version once, as the importer's ACER fields."""

    found: dict[tuple[str, int], dict[str, Any]] = {}
    for umm in umms:
        fields = acer_fields(umm)
        if fields is not None:
            found.setdefault((fields["messageId"], fields["version"]), fields)
    return list(found.values())


__all__ = [
    "MAX_FEED_BYTES",
    "UmmFeedError",
    "UmmFeedScan",
    "acer_fields",
    "acer_messages",
    "asset_type_for",
    "read_umm_feed",
    "scan_umm_feed",
    "split_message_id",
]
