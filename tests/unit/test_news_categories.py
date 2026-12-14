"""NEWS-2: the desk categories of a news item, from the one declared rule table.

Titles are real-looking: the REMIT lines are built by ``remit_text`` from the message's fields
(the wording is a consequence of the field, never the evidence), the feed lines are constructed
in the style of the registered publishers. A category is assigned only from evidence in the item;
an item that fits no rule stays ``other``.
"""

from __future__ import annotations

import pytest

from eurogas_nexus.domain.news.categories import (
    CATEGORIES,
    CATEGORY_RULES,
    EVENT_TYPE_CATEGORY,
    OUTAGE_CATEGORIES,
    PRIORITY,
    ItemEvidence,
    categorise,
)
from eurogas_nexus.domain.news.tagging import EVENT_TYPES, tag_text


def feed(title: str, summary: str = "", kind: str = "rss") -> ItemEvidence:
    """A feed item as the tagger would see it."""

    tags = tag_text(f"{title} {summary}")
    return ItemEvidence(
        source_kind=kind, title=title, summary=summary, event_types=tags.event_types,
        entity_kinds=tuple(e.kind for e in tags.entities),
    )


def remit(title: str, message_type: str) -> ItemEvidence:
    tags = tag_text(title, remit=True)
    return ItemEvidence(
        source_kind="remit_held", title=title, event_types=tags.event_types,
        entity_kinds=tuple(e.kind for e in tags.entities), remit_type=message_type,
    )


def test_every_rule_names_a_known_category_and_every_event_type_is_mapped_or_outage():
    assert {rule.category for rule in CATEGORY_RULES} <= set(CATEGORIES)
    assert set(PRIORITY) | {"other"} == set(CATEGORIES)
    assert set(EVENT_TYPES) - {"outage"} == set(EVENT_TYPE_CATEGORY)
    assert set(EVENT_TYPE_CATEGORY.values()) <= set(CATEGORIES)
    assert len({rule.rule_id for rule in CATEGORY_RULES}) == len(CATEGORY_RULES)


UGS = "UGS Bergermeer: planned unavailability from 11 Jan 2027 05:00 UTC to 03 Feb 2027 05:00 UTC"
ASGARD = "AAsgard: planned unavailability from 11 Jan 2027 05:00 UTC to 03 Feb 2027 05:00 UTC"


def test_a_remit_message_is_planned_or_unplanned_by_its_own_field_not_its_wording():
    # The wording says "planned", the stored field says unplanned: the field wins.
    assert categorise(remit(UGS, "unplanned")).primary == "outage_unplanned"
    assert categorise(remit(ASGARD, "planned")).primary == "outage_planned"
    # Wording that says "unplanned" while the field is "planned": still planned.
    unplanned_words = "Nyhamna: unplanned unavailability from 01 Dec 2026 to 02 Dec 2026"
    assert categorise(remit(unplanned_words, "planned")).primary == "outage_planned"
    # No stated type: no guess from the title.
    assert categorise(remit(UGS, "")).primary == "outage_unspecified"
    assert categorise(remit(UGS, "")).secondary == ()


def test_a_remit_message_is_not_recategorised_by_wording_such_as_storage_or_price():
    result = categorise(remit("UGS storage price auction: planned unavailability", "planned"))
    assert result.primary == "outage_planned"
    assert result.secondary == ()
    assert result.evidence == ("remit_planned:remit_type:planned",)


@pytest.mark.parametrize(
    ("title", "summary", "expected"),
    [
        ("Troll gas field: unplanned outage reduces Norwegian exports", "", "outage_unplanned"),
        ("Gassco declares force majeure at Kollsnes", "", "outage_unplanned"),
        ("Planned maintenance at Nyhamna reduces capacity in September", "", "outage_planned"),
        # Both readings: no evidence for either.
        ("Planned maintenance extended after an unplanned outage at Troll", "",
         "outage_unspecified"),
        # An outage with no word on planned or unplanned.
        ("Sleipner outage reported by operator", "", "outage_unspecified"),
        ("天然气管道中断，Nyhamna 检修", "", "outage_unspecified"),
        ("Update on Langeled flows to Easington", "", "supply"),
        ("LNG cargoes diverted from Zeebrugge to Asia", "", "supply"),
        ("Norwegian gas production rose in October", "", "supply"),
        ("Gas demand rises as cold snap grips north-west Europe", "", "demand"),
        ("Cold spell lifts heating degree days", "", "demand"),
        ("UK gas-fired generation hits a record", "", "demand"),
        ("Gas storage in the EU is 94% full", "", "storage"),
        ("Gas injections into Dutch storage slow in October", "", "storage"),
        ("EU storage filling target relaxed by the Commission", "", "storage"),
        ("Commission adopts delegated act on the network code for gas", "", "policy"),
        ("Ofgem consults on transmission tariffs", "", "policy"),
        ("Council lists three Iranian individuals", "Sanctions over cyber-attacks",
         "geopolitical"),
        ("Cyber-attacks: Council lists three Iranian individuals and one entity", "",
         "geopolitical"),
        ("Strike at LNG terminal threatens deliveries", "", "geopolitical"),
        ("制裁：欧盟理事会通过新一轮对俄限制措施", "", "geopolitical"),
        ("TTF front-month futures settle lower", "", "market"),
        ("THE publishes the results of the storage auction", "", "storage"),
        ("EEX exchange notice: auction calendar for 2027", "", "market"),
        ("欧洲天然气价格走低", "", "market"),
        ("欧洲天然气需求上升", "", "demand"),
        ("欧洲储气库注气放缓", "", "storage"),
        ("The minister visited a school", "A ceremony took place", "other"),
        ("Annual report published", "", "other"),
    ],
)
def test_feed_items_fall_in_the_desk_category_their_evidence_names(title, summary, expected):
    assert categorise(feed(title, summary)).primary == expected


def test_secondary_categories_are_kept_and_explained():
    # Storage rules: storage first, the regulation is secondary, with its rule as evidence.
    result = categorise(feed("Commission adopts regulation on gas storage filling targets"))
    assert result.primary == "storage"
    assert "policy" in result.secondary
    assert any(e.startswith("keyword_storage:") for e in result.evidence)
    assert result.as_dict()["category"] == "storage"
    # An outage outranks the political cause; geopolitics stays secondary.
    attack = categorise(feed("Attack on pipeline causes outage at Nord Stream compressor"))
    assert attack.primary in OUTAGE_CATEGORIES
    assert "geopolitical" in attack.secondary
    # Only one outage reading is ever shown.
    assert not set(attack.secondary) & set(OUTAGE_CATEGORIES)


def test_a_weak_word_needs_an_asset_entity_and_nothing_is_guessed_without_one():
    # "flows" names supply only beside a pipeline, terminal, field or operator.
    assert categorise(feed("Update on Langeled flows to Easington")).primary == "supply"
    assert categorise(feed("Traffic flows improve in the city centre")).primary == "other"
    assert categorise(feed("Deliveries of the report are delayed")).primary == "other"


def test_a_phrase_that_names_another_kind_of_storage_is_not_gas_storage():
    assert categorise(feed("Government backs battery storage projects")).primary == "other"
    assert categorise(feed("Carbon storage licences awarded")).primary == "other"


def test_keywords_are_whole_words_and_an_item_without_evidence_is_other():
    # "planned" inside "unplanned" does not make a planned outage.
    assert categorise(feed("Unplanned outage at Troll")).primary == "outage_unplanned"
    # "spot" inside another word is not a market word.
    assert categorise(feed("Hotspots of unrest reviewed")).primary == "other"
    assert categorise(ItemEvidence(source_kind="rss")).primary == "other"


def test_an_outage_event_in_a_source_that_is_not_a_feed_or_remit_adds_no_outage_category():
    odd = ItemEvidence(source_kind="", title="Troll outage", event_types=("outage",))
    assert categorise(odd).primary == "other"
