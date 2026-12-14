"""NEWS-1: ``GET /api/news``, ``GET /api/news/{item_id}`` and ``POST /api/news/{item_id}/note``.

Items come from the constructed GOV.UK feed fixture and a held REMIT message; matches to the
book are computed only in the books the caller may see. The AI note is exercised with a stub
model in place of the governed provider call; no provider is called.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application.news_ingest import poll_source, sync_remit_items
from eurogas_nexus.db.models import AuditEventRecord, NewsItemRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.domain.news.categories import CATEGORIES
from eurogas_nexus.domain.news.sources import news_source
from tests.fixtures.news_seed import (
    FakeFetcher,
    book,
    cargoes,
    contract,
    govuk_feed,
    remit,
    store,
)

PUBLIC = "test-public-api-token"
LANGELED = "Update on Langeled flows to Easington"


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    url, engine = store(tmp_path)
    now = datetime.now(UTC)
    headers = {}
    with Session(engine) as session:
        session.add_all([book("uk-nbp", "EGN-UK", now), book("nl-ttf", "EGN-NL", now)])
        session.add(contract("uk-supply", "NBP", "uk-nbp", now))
        session.add(contract("nl-supply", "TTF", "nl-ttf", now))
        session.add_all(cargoes(now, [("C1", "Arctic Voyager", "Gate terminal", "nl-ttf")]))
        session.add_all(remit(now, "UMM-NYH", "Nyhamna"))
        session.commit()
        sync_remit_items(session, now=now)
        poll_source(session, news_source("govuk-desnz"), fetch=FakeFetcher(govuk_feed()),
                    now=now)
        for name, scopes in (("head", ["BOOKS:*", "*"]), ("uk", ["BOOKS:ENTITY:EGN-UK"])):
            principal = create_identity_principal(
                session, name=name, display_name=name, role="ANALYST", data_scopes=scopes
            )
            _key, bearer = create_identity_api_key(
                session, principal.principal_id, display_name="t", scopes=["*"]
            )
            headers[name] = {"X-Eurogas-Api-Key": PUBLIC, "X-Eurogas-Identity": bearer}
        ids = {row.title: row.item_id for row in session.query(NewsItemRecord)}
        session.commit()
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_PORTFOLIO_ISOLATION", "true")
    return TestClient(create_app()), headers, ids, engine


def test_the_list_puts_my_books_items_first_and_filters(seeded):
    client, headers, ids, _engine = seeded
    response = client.get("/api/news", headers=headers["head"])
    assert response.status_code == 200, response.text
    body = response.json()
    rows = body["data"]
    assert len(rows) == 4
    assert rows[0]["title"] == LANGELED and rows[0]["relevance"]["score"] > 0
    assert rows[0]["relevance"]["roles"] == ["trader"]
    assert all(r["relevance"]["score"] == 0 for r in rows[2:])
    assert {s["source_id"] for s in body["meta"]["sources"]} >= {"remit-umm", "govuk-desnz",
                                                                 "eex-website"}
    assert body["meta"]["advisory"].startswith("Decision support")

    def titles(query):
        got = client.get(f"/api/news?{query}", headers=headers["head"])
        assert got.status_code == 200, got.text
        return [r["title"] for r in got.json()["data"]]

    assert titles("type=policy") == ["Consultation on gas storage regulation"]
    assert titles("type=sanction&country=RU") == ["New sanctions designations on LNG shipping"]
    assert LANGELED in titles("hub=nbp")
    assert titles("mine=true") == [LANGELED, "Consultation on gas storage regulation"]
    assert len(titles("source=remit-umm")) == 1
    timed = titles("order=time")
    assert len(timed) == 4 and timed[-1] == "Consultation on gas storage regulation"


@pytest.mark.parametrize(
    ("query", "code"),
    [("type=rumour", "type_unknown"), ("source=twitter", "source_unknown"),
     ("since=yesterday", "since_invalid"), ("order=random", "order_unknown")],
)
def test_a_filter_that_cannot_apply_is_a_422(seeded, query, code):
    client, headers, _ids, _engine = seeded
    response = client.get(f"/api/news?{query}", headers=headers["head"])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == code


def test_matches_stay_inside_the_callers_books(seeded):
    client, headers, ids, _engine = seeded
    rows = client.get("/api/news?mine=true", headers=headers["uk"]).json()["data"]
    assert [r["title"] for r in rows] == [LANGELED, "Consultation on gas storage regulation"]
    detail = client.get(f"/api/news/{ids[LANGELED]}", headers=headers["uk"]).json()["data"]
    assert {m["book_id"] for m in detail["linked_exposures"]} == {"uk-nbp"}


def test_an_item_carries_its_source_terms_exposures_and_cited_rule_note(seeded):
    client, headers, ids, _engine = seeded
    response = client.get(f"/api/news/{ids[LANGELED]}", headers=headers["head"])
    assert response.status_code == 200, response.text
    item = response.json()["data"]
    assert item["url"].startswith("https://www.gov.uk/government/news/")
    assert item["source"]["licence"].startswith("Open Government Licence")
    assert item["source"]["terms_url"].startswith("https://")
    assert item["linked_event_key"] == "outage:UMM-NYH"
    assert [m["kind"] for m in item["linked_exposures"]] == ["contract"]
    assert [r["title"] for r in item["related"]][0].startswith("Nyhamna")
    note = item["note"]
    assert note["basis"] == "rule" and note["label"] is None
    cited = {c for s in note["sentences"] for c in s["cites"]}
    assert cited <= {c["id"] for c in note["citations"]}
    assert note["citations"][0]["item_id"] == ids[LANGELED]
    assert client.get("/api/news/nw-none", headers=headers["head"]).status_code == 404


def test_the_note_with_ai_off_is_the_rule_note(seeded):
    client, headers, ids, _engine = seeded
    response = client.post(f"/api/news/{ids[LANGELED]}/note", json={"language": "en"},
                           headers=headers["head"])
    assert response.status_code == 200, response.text
    note = response.json()["data"]
    assert note["basis"] == "rule" and note["ai"]["status"] == "off"
    assert client.post(f"/api/news/{ids[LANGELED]}/note", json={"language": "fr"},
                       headers=headers["head"]).status_code == 422


class _Stub:
    def __init__(self, reply):
        self.reply = reply

    def __call__(self, messages):
        return self.reply

    def audit_summary(self):
        return {"use": "news_note", "prompt_version": "news-note-2026.11.25",
                "model_id": "stub"}


@pytest.mark.parametrize("grounded", [True, False])
def test_the_ai_note_is_shown_labelled_only_when_grounded_and_is_audited(
    seeded, monkeypatch, grounded
):
    from eurogas_nexus.api.routes.public import explain

    client, headers, ids, engine = seeded
    text = ("Gassco AS states 25 mcm/d unavailable of 145 mcm/d technical." if grounded
            # Not a figure any clock time can put in the evidence (its REMIT times follow the
            # wall clock: "40" was in them at minute 40, CI 2026-12-14).
            else "Gassco AS states 75 mcm/d unavailable.")
    reply = json.dumps({"sentences": [
        {"text": "The department reports an unplanned outage at Nyhamna.", "cites": ["N1"]},
        {"text": text, "cites": ["F1"]},
    ]})
    seen = {}

    def fake_model_for(principal, *, answer=False, use="explain"):
        seen["use"] = use
        return _Stub(reply)

    monkeypatch.setattr(explain, "_model_for", fake_model_for)
    # The note touches the book (deal-level lines): sent only on the administrator's opt-in.
    from eurogas_nexus.application import ai_controls

    monkeypatch.setattr(ai_controls, "ai_sharing",
                        lambda _session=None: {"counterparty_names": False, "deal_level": True})
    response = client.post(f"/api/news/{ids[LANGELED]}/note", json={"language": "en"},
                           headers=headers["head"])
    assert response.status_code == 200, response.text
    body = response.json()
    note = body["data"]
    assert seen["use"] == "news_note"
    if grounded:
        assert note["basis"] == "model" and note["label"] == "AI-generated"
        assert note["ai"]["prompt_version"] == "news-note-2026.11.25"
        assert body["meta"]["warnings"] == []
    else:
        assert note["basis"] == "rule" and note["label"] is None
        assert note["ai"]["status"] == "refused" and note["ai"]["check"] == "number"
        assert "grounding check" in body["meta"]["warnings"][0]
    with Session(engine) as session:
        audit = (session.query(AuditEventRecord)
                 .filter(AuditEventRecord.action == "ai.news_note").one())
        assert audit.resource == f"news:{ids[LANGELED]}"
        assert audit.outcome.startswith("model" if grounded else "rule")


def test_without_a_runtime_store_the_list_is_empty_and_says_why(monkeypatch):
    monkeypatch.delenv("RUNTIME_STORE_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    client = TestClient(create_app(), headers={"X-Eurogas-Api-Key": PUBLIC})
    response = client.get("/api/news")
    assert response.status_code == 200
    assert response.json()["data"] == []
    assert client.get("/api/news/nw-x").status_code == 503


def test_a_note_on_the_book_is_written_by_rule_without_the_deal_level_opt_in(seeded, monkeypatch):
    """Small-desk 3.6: deal-level lines (the book matches) never reach a model by default."""

    from eurogas_nexus.api.routes.public import explain

    client, headers, ids, _engine = seeded
    asked = []

    def fake_model_for(principal, *, answer=False, use="explain"):
        stub = _Stub("{}")
        original = stub.__call__

        def call(messages):
            asked.append(messages)
            return original(messages)

        stub.__call__ = call
        return stub

    monkeypatch.setattr(explain, "_model_for", fake_model_for)
    response = client.post(f"/api/news/{ids[LANGELED]}/note", json={"language": "en"},
                           headers=headers["head"])
    assert response.status_code == 200, response.text
    note = response.json()["data"]
    assert note["basis"] == "rule" and note["ai"]["status"] == "off"
    assert asked == []


def _by_title(client, headers, query=""):
    response = client.get(f"/api/news?{query}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_each_item_carries_its_desk_category_and_the_remit_one_its_outage_state(seeded):
    client, headers, _ids, _engine = seeded
    body = _by_title(client, headers["head"])
    got = {r["title"]: r for r in body["data"]}
    remit_row = next(r for r in body["data"] if r["source_id"] == "remit-umm")
    # The seeded message states "Unplanned": the field, not the wording, decides.
    assert remit_row["category"] == "outage_unplanned"
    assert remit_row["category_evidence"] == ["remit_unplanned:remit_type:unplanned"]
    outage = remit_row["outage"]
    assert outage["status"] == "active" and outage["event_type"] == "unplanned"
    assert outage["unit"] == "mcm/d" and outage["unavailable_capacity"] == 25
    assert outage["technical_capacity"] == 145
    assert outage["start_utc"] < outage["end_utc"]
    assert got["Consultation on gas storage regulation"]["category"] == "storage"
    assert got["Consultation on gas storage regulation"]["categories_secondary"] == ["policy"]
    assert got["New sanctions designations on LNG shipping"]["category"] == "geopolitical"
    # Old fields stay: event types are unchanged for existing API users.
    assert "outage" in remit_row["event_types"]
    assert got["Consultation on gas storage regulation"]["event_types"] == ["policy"]
    # A feed item linked to the open outage carries the same outage state.
    linked = got[LANGELED]
    assert linked["linked_event_key"] == "outage:UMM-NYH"
    assert linked["outage"]["status"] == "active"


def test_the_category_filter_is_repeatable_and_counts_ignore_it(seeded):
    client, headers, _ids, _engine = seeded
    everything = _by_title(client, headers["head"])
    counts = everything["meta"]["category_counts"]
    assert set(counts) == set(CATEGORIES)
    assert sum(counts.values()) == len(everything["data"]) == 4
    assert counts["outage_unplanned"] == 2 and counts["geopolitical"] == 1
    assert counts["storage"] == 1

    only = _by_title(client, headers["head"], "category=storage")
    assert [r["category"] for r in only["data"]] == ["storage"]
    # The counts do not narrow with the category filter, so every tab keeps its number.
    assert only["meta"]["category_counts"] == counts

    two = _by_title(client, headers["head"], "category=storage&category=geopolitical")
    assert {r["category"] for r in two["data"]} == {"storage", "geopolitical"}
    comma = _by_title(client, headers["head"], "category=storage,geopolitical")
    assert [r["item_id"] for r in comma["data"]] == [r["item_id"] for r in two["data"]]

    # "outage" is the three outage categories together.
    outages = _by_title(client, headers["head"], "category=outage")
    assert {r["source_id"] for r in outages["data"]} == {"remit-umm", "govuk-desnz"}
    assert {r["category"] for r in outages["data"]} == {"outage_unplanned"}
    empty = _by_title(client, headers["head"], "category=market")
    assert empty["data"] == [] and empty["meta"]["category_counts"]["market"] == 0


def test_counts_follow_the_other_filters_and_the_book_filter(seeded):
    client, headers, _ids, _engine = seeded
    nbp = _by_title(client, headers["head"], "hub=NBP&category=other")["meta"]["category_counts"]
    rows = _by_title(client, headers["head"], "hub=NBP")["data"]
    assert sum(nbp.values()) == len(rows)
    mine = _by_title(client, headers["uk"], "mine=true&category=storage")
    assert sum(mine["meta"]["category_counts"].values()) == 2
    assert [r["category"] for r in mine["data"]] == ["storage"]
    # A limit trims the rows, never the counts.
    limited = _by_title(client, headers["head"], "limit=1")
    assert len(limited["data"]) == 1
    assert sum(limited["meta"]["category_counts"].values()) == 4


def test_an_unknown_category_is_a_422(seeded):
    client, headers, _ids, _engine = seeded
    response = client.get("/api/news?category=rumours", headers=headers["head"])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "category_unknown"


def test_the_detail_carries_the_category_too(seeded):
    client, headers, ids, _engine = seeded
    item = client.get(f"/api/news/{ids[LANGELED]}", headers=headers["head"]).json()["data"]
    assert item["category"] in CATEGORIES and item["outage"]["status"] == "active"
