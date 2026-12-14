"""Desk categories of a news item: how a gas desk files what it reads (NEWS-2).

A gas desk reads the wire by what it does to the balance, not by publisher: an outage (planned
or not), supply, demand, storage, policy, geopolitics, market. :func:`categorise` assigns each
item one **primary** category and any **secondary** ones from evidence in the item itself, by
the single declared table :data:`CATEGORY_RULES`; nothing is guessed, and an item that fits no
rule is ``other``.

Evidence, in the order a rule may use it:

* **The source's own field.** A REMIT message's own unavailability type (``planned`` or
  ``unplanned`` as stored on the message) decides ``outage_planned`` or ``outage_unplanned``;
  wording is never consulted for a REMIT message. A message that states neither is
  ``outage_unspecified``.
* **The existing event type** the deterministic tagger (``tagging.EVENT_TYPES``) already
  assigned, mapped as stated in :data:`EVENT_TYPE_CATEGORY`.
* **Entity kinds** the tagger found (a pipeline, terminal, field or operator), which make a
  weak word such as "flows" or "deliveries" evidence of supply.
* **Keyword patterns**, English as whole words and Chinese as substrings (Chinese has no word
  spaces), declared in the table, for a feed item.

Mapping from the existing event types (the types themselves stay on the item, unchanged):
``outage`` -> the outage categories; ``sanction``, ``geopolitical`` and ``strike`` ->
``geopolitical``; ``policy`` -> ``policy``; ``weather`` -> ``demand`` (the desk reads weather
as demand).

Decision between categories is by :data:`PRIORITY` (an outage outranks the political cause
that produced it; policy outranks the subject it regulates, so a storage-filling regulation
reads as storage but a supply-security regulation as policy), and every other matching
category is kept as a secondary one. A feed item that matches both planned and unplanned
wording is ``outage_unspecified``: two readings are no evidence for either.

Import-safe: no database, web or network import.

新闻的交易台分类：停运（计划/非计划）、供应、需求、储气、政策、地缘、市场；
依据来自条目自身的来源字段、既有事件类型、实体种类与声明的关键词，无依据者为 other。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

#: Every category, in the order the API lists counts.
CATEGORIES = (
    "outage_unplanned",
    "outage_planned",
    "outage_unspecified",
    "supply",
    "demand",
    "storage",
    "policy",
    "geopolitical",
    "market",
    "other",
)
OUTAGE_CATEGORIES = ("outage_unplanned", "outage_planned", "outage_unspecified")

#: Which category wins when several match (the rest become secondary).
PRIORITY = (
    "outage_unplanned",
    "outage_planned",
    "outage_unspecified",
    "geopolitical",
    "storage",
    "policy",
    "supply",
    "demand",
    "market",
)

#: The existing tagger event types and the category each evidences.
EVENT_TYPE_CATEGORY: dict[str, str] = {
    "sanction": "geopolitical",
    "geopolitical": "geopolitical",
    "strike": "geopolitical",
    "policy": "policy",
    "weather": "demand",
}

FEED_KINDS = ("rss", "atom")


def _events_for(category: str) -> tuple[str, ...]:
    return tuple(event for event, mapped in EVENT_TYPE_CATEGORY.items() if mapped == category)


@dataclass(frozen=True, slots=True)
class Rule:
    """One row of the table: what evidences a category.

    A rule matches when its gates hold (``source_kinds``, ``remit_types``, ``with_event``)
    and any trigger fires (``event_types``, ``keywords``, ``keywords_zh``, or
    ``asset_keywords`` together with an entity of ``entity_kinds``). ``exclude`` phrases
    switch the keyword triggers off (not the event types) when they are present, so "battery
    storage" is not gas storage.
    """

    rule_id: str
    category: str
    source_kinds: tuple[str, ...] = ()
    #: For a REMIT message: its own stored unavailability type (``""`` is "not stated").
    remit_types: tuple[str, ...] | None = None
    #: Gate: the item must carry this tagger event type.
    with_event: str | None = None
    event_types: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    keywords_zh: tuple[str, ...] = ()
    asset_keywords: tuple[str, ...] = ()
    entity_kinds: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()


_ASSET_KINDS = ("pipeline", "terminal", "field", "tso")

#: The one declared table. Order is for reading only; :data:`PRIORITY` decides.
CATEGORY_RULES: tuple[Rule, ...] = (
    # Outages. A REMIT message: its own field, never its wording.
    Rule("remit_unplanned", "outage_unplanned", source_kinds=("remit_held",),
         remit_types=("unplanned",)),
    Rule("remit_planned", "outage_planned", source_kinds=("remit_held",),
         remit_types=("planned",)),
    Rule("remit_unstated", "outage_unspecified", source_kinds=("remit_held",),
         remit_types=("",)),
    # A feed item the tagger already calls an outage: planned or unplanned only when it says so.
    Rule("feed_unplanned", "outage_unplanned", source_kinds=FEED_KINDS, with_event="outage",
         keywords=("unplanned", "unscheduled", "unexpected outage", "force majeure",
                   "tripped", "emergency shutdown", "emergency shut"),
         keywords_zh=("非计划", "计划外", "不可抗力", "紧急停")),
    Rule("feed_planned", "outage_planned", source_kinds=FEED_KINDS, with_event="outage",
         keywords=("planned", "scheduled maintenance", "annual maintenance", "turnaround"),
         keywords_zh=("计划检修", "计划性", "年度检修")),
    Rule("feed_outage", "outage_unspecified", source_kinds=FEED_KINDS, event_types=("outage",),
         keywords_zh=("停运", "中断", "检修", "关停")),
    # Geopolitics: sanctions, conflict, labour action and transit disputes.
    Rule("event_geopolitical", "geopolitical", event_types=_events_for("geopolitical"),
         keywords=("transit dispute", "transit agreement", "transit contract", "transit fee"),
         keywords_zh=("制裁", "禁运", "冲突", "战争", "袭击", "破坏", "地缘", "罢工", "过境")),
    # Storage: fill, injection and withdrawal, storage rules.
    Rule("keyword_storage", "storage",
         keywords=("storage", "injection", "injections", "fill level", "filling level",
                   "storage level", "working gas", "gas in storage", "storage stocks",
                   "storage filling", "filling trajectory"),
         keywords_zh=("储气", "注气", "采气", "储备", "充满率"),
         exclude=("battery", "batteries", "carbon", "co2", "hydrogen", "energy storage",
                  "heat storage")),
    # Policy: regulation, tariffs, caps, targets.
    Rule("event_policy", "policy", event_types=_events_for("policy"),
         keywords=("price cap", "gas price cap", "market correction mechanism",
                   "storage target", "filling target"),
         keywords_zh=("法规", "条例", "指令", "关税", "监管", "目标", "上限", "理事会", "委员会",
                      "立法")),
    # Supply: pipeline flows, production, LNG arrivals and diversions.
    Rule("keyword_supply", "supply",
         keywords=("lng cargo", "lng cargoes", "lng arrival", "lng arrivals", "lng imports",
                   "diverted", "diversion", "diversions", "pipeline flows", "gas flows",
                   "gas production", "production", "send-out", "sendout", "exports",
                   "supply cut", "supply disruption"),
         keywords_zh=("供应", "产量", "产气", "管输", "进口", "出口", "船货", "改航"),
         asset_keywords=("flows", "deliveries", "nominations", "supply", "supplies", "output",
                         "volumes"),
         entity_kinds=_ASSET_KINDS),
    # Demand: weather-driven demand, gas for power, industry.
    Rule("event_demand", "demand", event_types=_events_for("demand"),
         keywords=("demand", "gas demand", "consumption", "gas-fired", "gas for power",
                   "gas-for-power", "power burn", "heating demand", "industrial demand",
                   "heating degree"),
         keywords_zh=("需求", "用气", "消费", "气温", "发电用气")),
    # Market: prices, auctions, exchange notices.
    Rule("keyword_market", "market",
         keywords=("price", "prices", "auction", "auctions", "futures", "spot", "benchmark",
                   "settlement price", "exchange notice", "market notice", "forward curve",
                   "trading volumes", "liquidity"),
         keywords_zh=("价格", "拍卖", "期货", "现货", "交易所", "基准")),
)


def _word_pattern(words: Iterable[str]) -> re.Pattern[str] | None:
    alternatives = sorted({re.escape(word) for word in words}, key=len, reverse=True)
    if not alternatives:
        return None
    return re.compile(r"(?<![\w])(" + "|".join(alternatives) + r")(?![\w])", re.IGNORECASE)


def _substring_pattern(words: Iterable[str]) -> re.Pattern[str] | None:
    alternatives = sorted({re.escape(word) for word in words}, key=len, reverse=True)
    return re.compile("|".join(alternatives)) if alternatives else None


@dataclass(frozen=True, slots=True)
class _Compiled:
    rule: Rule
    words: re.Pattern[str] | None
    zh: re.Pattern[str] | None
    asset: re.Pattern[str] | None
    exclude: re.Pattern[str] | None


_COMPILED: tuple[_Compiled, ...] | None = None


def _compiled() -> tuple[_Compiled, ...]:
    global _COMPILED
    if _COMPILED is None:
        _COMPILED = tuple(
            _Compiled(rule, _word_pattern(rule.keywords), _substring_pattern(rule.keywords_zh),
                      _word_pattern(rule.asset_keywords), _word_pattern(rule.exclude))
            for rule in CATEGORY_RULES
        )
    return _COMPILED


@dataclass(frozen=True, slots=True)
class ItemEvidence:
    """What :func:`categorise` reads of an item."""

    #: The registry's source kind (``remit_held``, ``rss`` or ``atom``).
    source_kind: str
    title: str = ""
    summary: str = ""
    #: The tagger's event types and entity kinds, as stored on the item.
    event_types: tuple[str, ...] = ()
    entity_kinds: tuple[str, ...] = ()
    #: A REMIT message's own stored unavailability type (``planned``, ``unplanned`` or
    #: ``""`` when it states neither); ``None`` for an item that is not a REMIT message.
    remit_type: str | None = None


@dataclass(frozen=True, slots=True)
class Categorisation:
    """The categories of one item and the rules that evidence them."""

    primary: str
    secondary: tuple[str, ...] = ()
    #: ``rule_id:trigger`` for each matching rule (primary's first), for the reader's "why".
    evidence: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {"category": self.primary, "categories_secondary": list(self.secondary),
                "category_evidence": list(self.evidence)}


def _fires(compiled: _Compiled, item: ItemEvidence, text: str) -> str | None:
    """The trigger that fires for ``compiled.rule`` on ``item``, or ``None``."""

    rule = compiled.rule
    if rule.source_kinds and item.source_kind not in rule.source_kinds:
        return None
    if rule.remit_types is not None:
        return ("remit_type:" + (item.remit_type or "unstated")
                if item.remit_type is not None and item.remit_type in rule.remit_types
                else None)
    if item.remit_type is not None:
        # A REMIT message is categorised by its own field alone, never by its wording.
        return None
    if rule.with_event and rule.with_event not in item.event_types:
        return None
    for event in rule.event_types:
        if event in item.event_types:
            return f"event:{event}"
    if compiled.exclude is None or not compiled.exclude.search(text):
        if compiled.words is not None and (hit := compiled.words.search(text)):
            return f"keyword:{hit.group(0).casefold()}"
        if compiled.zh is not None and (hit := compiled.zh.search(text)):
            return f"keyword:{hit.group(0)}"
        if (compiled.asset is not None and rule.entity_kinds
                and any(kind in rule.entity_kinds for kind in item.entity_kinds)
                and (hit := compiled.asset.search(text))):
            return f"asset:{hit.group(0).casefold()}"
    return None


def categorise(item: ItemEvidence) -> Categorisation:
    """The primary and secondary categories of ``item`` from :data:`CATEGORY_RULES`."""

    text = f"{item.title}\n{item.summary}"
    matched: dict[str, list[str]] = {}
    for compiled in _compiled():
        trigger = _fires(compiled, item, text)
        if trigger is not None:
            matched.setdefault(compiled.rule.category, []).append(
                f"{compiled.rule.rule_id}:{trigger}")
    if all(kind in matched for kind in _PAIR_CATEGORIES):
        # Planned and unplanned wording together is no evidence for either.
        both = [*matched.pop("outage_planned"), *matched.pop("outage_unplanned")]
        matched.setdefault("outage_unspecified", []).extend(both)
    ordered = [category for category in PRIORITY if category in matched]
    if not ordered:
        return Categorisation("other")
    outage = [c for c in ordered if c in OUTAGE_CATEGORIES]
    primary = ordered[0]
    # One outage reading at most: "unspecified" yields to a stated one from the same item.
    secondary = tuple(c for c in ordered[1:] if c not in outage)
    return Categorisation(primary, secondary, tuple(e for c in ordered for e in matched[c]))


_PAIR_CATEGORIES = ("outage_planned", "outage_unplanned")


def is_outage(category: str) -> bool:
    return category in OUTAGE_CATEGORIES


__all__ = [
    "CATEGORIES",
    "CATEGORY_RULES",
    "EVENT_TYPE_CATEGORY",
    "FEED_KINDS",
    "OUTAGE_CATEGORIES",
    "PRIORITY",
    "Categorisation",
    "ItemEvidence",
    "Rule",
    "categorise",
    "is_outage",
]
