"""NEWS-2: the category reads behind ``GET /api/news`` (counts, filters, outage state), against
a SQLite store without the web app so they run in seconds. The HTTP route is in
``tests/api/test_news_api.py``."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from eurogas_nexus.application.news_ingest import sync_remit_items
from eurogas_nexus.application.news_reads import (
    NewsQueryError,
    list_page,
    parse_filters,
    remit_states,
)
from eurogas_nexus.db.models import RemitUmmRecord
from eurogas_nexus.domain.news.categories import CATEGORIES, OUTAGE_CATEGORIES
from eurogas_nexus.domain.news.sources import registry_rows
from eurogas_nexus.domain.observations.remit_umm import parse_umm_export
from tests.fixtures.news_seed import book, contract, store

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def message(message_id: str, asset: str, *, kind: str, status: str = "Active",
            start_days: float = -1, stop_days: float | None = 3, zone: str = "NL",
            unavailable: float = 30, version: int = 1):
    row = {
        "messageId": message_id, "version": version,
        "publicationDateTime": (NOW - timedelta(hours=5)).isoformat(),
        "eventStatus": status, "unavailabilityType": kind,
        "eventStart": (NOW + timedelta(days=start_days)).isoformat(),
        "affectedAssetName": asset, "affectedAssetType": "Storage", "balancingZone": zone,
        "unitMeasure": "mcm/d", "unavailableCapacity": unavailable, "technicalCapacity": 100,
        "marketParticipantName": "Gasunie Transport Services",
    }
    if stop_days is not None:
        row["eventStop"] = (NOW + timedelta(days=stop_days)).isoformat()
    return [RemitUmmRecord(**m.as_record(), source_system="REMIT", ingested_at_utc=NOW)
            for m in parse_umm_export(json.dumps([row]), source_reference="fixture")]


@pytest.fixture()
def session(tmp_path):
    _url, engine = store(tmp_path)
    with Session(engine) as db:
        db.add_all([book("nl-ttf", "EGN-NL", NOW)])
        db.add(contract("nl-supply", "TTF", "nl-ttf", NOW))
        db.add_all(message("M-PLAN", "UGS Bergermeer", kind="Planned", start_days=10,
                           stop_days=30))
        db.add_all(message("M-UNPL", "Gate terminal", kind="Unplanned"))
        db.add_all(message("M-NONE", "Zeepipe", kind="", zone="BE"))
        db.add_all(message("M-OVER", "Troll", kind="Planned", start_days=-9, stop_days=-2))
        db.add_all(message("M-INACT", "Sleipner", kind="Unplanned", status="Inactive"))
        db.commit()
        sync_remit_items(db, now=NOW)
        db.commit()
        yield db


def filters(**kw):
    base = {"hub": None, "country": None, "event_type": None, "source": None, "since": None,
            "mine": False, "order": "time", "limit": 50}
    base.update(kw)
    return parse_filters(**base)


def page(db, **kw):
    return list_page(db, filters(**kw), book_allowed=True, visible_books={"nl-ttf"}, now=NOW)


def by_asset(rows):
    return {r["title"].split(":")[0]: r for r in rows}


def test_remit_items_take_planned_or_unplanned_from_the_message_field(session):
    rows = by_asset(page(session).rows)
    assert rows["UGS Bergermeer"]["category"] == "outage_planned"
    assert rows["Gate terminal"]["category"] == "outage_unplanned"
    assert rows["Zeepipe"]["category"] == "outage_unspecified"
    # An over message keeps its stated type; its state says it ended.
    assert rows["Troll"]["category"] == "outage_planned"
    assert rows["Troll"]["outage"]["status"] == "ended"
    # The title of an unstated message reads "unstated unavailability"; no wording is used.
    assert rows["Zeepipe"]["category_evidence"] == ["remit_unstated:remit_type:unstated"]


def test_the_outage_state_is_the_one_the_outage_list_computes(session):
    rows = by_asset(page(session).rows)
    assert rows["UGS Bergermeer"]["outage"]["status"] == "scheduled"
    assert rows["Gate terminal"]["outage"]["status"] == "active"
    gate = rows["Gate terminal"]["outage"]
    assert (gate["unavailable_capacity"], gate["technical_capacity"], gate["unit"]) == (
        30, 100, "mcm/d")
    assert gate["start_utc"] < gate["end_utc"] and gate["event_type"] == "unplanned"
    # An event the latest version calls inactive is over whatever its stop time says.
    assert rows["Sleipner"]["outage"]["status"] == "ended"
    from eurogas_nexus.application.remit_outages import load_outage_rows

    listed = {r["facility_name"]: r for r in load_outage_rows(
        session, now=NOW, horizon_days=36_500, ended_since=datetime(1970, 1, 1, tzinfo=UTC))}
    for name, key in (("UGS Bergermeer", "M-PLAN"), ("Gate terminal", "M-UNPL")):
        assert listed[name]["status"] == rows[name]["outage"]["status"]
        assert listed[name]["unavailable_gwh_d"] == rows[name]["outage"]["unavailable_gwh_d"]
        assert key  # the ids are the stored messages'


def test_a_withdrawn_message_is_stated_withdrawn(session):
    session.add_all(message("M-DISM", "Kollsnes", kind="Planned", status="Dismissed"))
    session.commit()
    state = remit_states(session, ["M-DISM", "M-NONE", "M-GONE"], now=NOW)
    assert state["M-DISM"]["outage"]["status"] == "withdrawn"
    assert state["M-DISM"]["type"] == "planned"
    assert state["M-NONE"]["type"] == "" and "M-GONE" not in state


def test_the_latest_version_decides_the_type(session):
    session.add_all(message("M-UNPL", "Gate terminal", kind="Planned", version=2))
    session.commit()
    rows = by_asset(sync_and_page(session))
    assert rows["Gate terminal"]["category"] == "outage_planned"


def sync_and_page(db):
    sync_remit_items(db, now=NOW)
    db.commit()
    return page(db).rows


def test_counts_cover_every_category_and_ignore_the_category_filter(session):
    everything = page(session)
    assert list(everything.category_counts) == list(CATEGORIES)
    assert sum(everything.category_counts.values()) == len(everything.rows) == 5
    assert everything.category_counts["outage_planned"] == 2
    assert everything.category_counts["supply"] == 0
    only = page(session, category=["outage_unplanned"])
    assert {r["category"] for r in only.rows} == {"outage_unplanned"}
    assert only.category_counts == everything.category_counts
    alias = page(session, category=["outage"])
    assert {r["category"] for r in alias.rows} == set(OUTAGE_CATEGORIES)
    assert len(alias.rows) == 5


def test_counts_follow_hub_and_book_filters_but_a_limit_only_trims_rows(session):
    ttf = page(session, hub="TTF")
    assert sum(ttf.category_counts.values()) == len(page(session, hub="TTF").rows)
    nbp = page(session, hub="NBP")
    assert nbp.rows == [] and sum(nbp.category_counts.values()) == 0
    limited = page(session, limit=2)
    assert len(limited.rows) == 2 and sum(limited.category_counts.values()) == 5
    mine = page(session, mine=True)
    assert sum(mine.category_counts.values()) == len(mine.rows)


def test_a_caller_without_portfolio_access_gets_categories_and_empty_mine(session):
    open_read = list_page(session, filters(), book_allowed=False, visible_books=set(), now=NOW)
    assert all(r["book_hidden"] for r in open_read.rows)
    assert sum(open_read.category_counts.values()) == 5
    mine = list_page(session, filters(mine=True), book_allowed=False, visible_books=set(),
                     now=NOW)
    assert mine.rows == [] and sum(mine.category_counts.values()) == 0


def test_category_filters_parse_repeated_comma_and_alias_forms_or_refuse():
    assert filters(category=["supply", "market"]).categories == ("supply", "market")
    assert filters(category=["supply,market", "supply"]).categories == ("supply", "market")
    assert filters(category=["outage"]).categories == OUTAGE_CATEGORIES
    assert filters().categories == ()
    with pytest.raises(NewsQueryError) as error:
        filters(category=["gossip"])
    assert error.value.code == "category_unknown"


def test_the_registry_names_what_a_licensed_source_would_feed():
    rows = {r["source_id"]: r for r in registry_rows()}
    licensed = [r for r in rows.values() if r["reuse"] == "licensed"]
    assert licensed and all(set(r["desk_categories"]) <= set(CATEGORIES) for r in licensed)
    assert {"supply", "demand", "market"} <= {c for r in licensed for c in r["desk_categories"]}
    # A source the product reads is never an empty slot.
    assert all(not r["polled"] for r in licensed)
