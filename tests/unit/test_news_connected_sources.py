"""NEWS-1: the Council of the EU, EIA and ACER feeds as their publishers shape them, the
filter that narrows a general feed to the desk's subject, and the scheduler's news poll.

The feeds are constructed fixtures in the formats read from the publishers on 2026-12-10
(``tests/fixtures/news``; each header says so); nothing here touches the network.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session, sessionmaker

from eurogas_nexus.application import news_ingest
from eurogas_nexus.application.news_ingest import (
    HOOK_EVERY,
    POLL_ENV,
    entry_ref,
    poll_news_if_due,
    poll_source,
)
from eurogas_nexus.db.models import MarketEventRecord, NewsItemRecord, NewsSourcePollRecord
from eurogas_nexus.domain.news.feeds import parse_feed
from eurogas_nexus.domain.news.sources import (
    ENTRY_REFS,
    EXCLUDED_SOURCES,
    NEWS_SOURCES,
    entry_kept,
    feed_url_refusal,
    news_source,
    poll_refusal,
    registry_rows,
)
from tests.fixtures.news_seed import FIXTURES, FeedsFetcher, store

NOW = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)
COUNCIL = news_source("eu-council-press")
EIA = news_source("eia-whats-new")
ACER = news_source("acer-news")


@pytest.fixture(autouse=True)
def _fresh_hook():
    news_ingest._HOOK_STATE.clear()
    yield
    news_ingest._HOOK_STATE.clear()


def _items(session, source_id: str) -> list[NewsItemRecord]:
    return (session.query(NewsItemRecord).filter(NewsItemRecord.source_id == source_id)
            .order_by(NewsItemRecord.published_at_utc).all())


# ------------------------------------------------------------------------------- registry


def test_each_new_source_is_on_its_publishers_host_with_its_terms_and_a_valid_identity():
    for source in (COUNCIL, EIA, ACER):
        assert poll_refusal(source) == ""
        assert feed_url_refusal(source, source.feed_url) == ""
        assert source.reuse == "permitted" and source.terms_quote and source.attribution
    for source in (*NEWS_SOURCES, *EXCLUDED_SOURCES):
        assert source.entry_ref in ENTRY_REFS, source.source_id
    # Terms that permit are not enough: GDELT has no reader and Gassco no stated reuse terms.
    assert "reuse is unknown" in poll_refusal(news_source("gdelt-events"))
    assert "reuse is unknown" in poll_refusal(news_source("gassco-umm-site"))
    rows = {row["source_id"]: row for row in registry_rows()}
    assert rows["eu-council-press"]["categories"] == list(COUNCIL.categories)
    assert rows["eia-whats-new"]["keywords"] == list(EIA.keywords)
    assert rows["acer-news"]["keywords"] == ["gas", "LNG", "REMIT"]
    assert rows["acer-news"]["polled"] is True and rows["gdelt-events"]["polled"] is False


@pytest.mark.parametrize(
    ("source", "title", "summary", "categories", "kept"),
    [
        (COUNCIL, "Any title", "", ("ENERGY",), True),
        (COUNCIL, "Any title", "", ("Fisheries", "sanctions"), True),
        (COUNCIL, "Energy of the creative sector", "energy", (), False),
        (EIA, "Weekly Natural Gas Storage Report", "", (), True),
        (EIA, "Short-term energy outlook", "", (), True),
        (EIA, "Outlook", "U.S. LNG exports rise", (), True),
        (EIA, "RLNGX index and unnatural gases", "", (), False),
        (EIA, "Weekly Coal Production", "", ("natural gas",), False),
        (news_source("govuk-desnz"), "Anything", "", (), True),
        (replace(EIA, categories=("Energy",)), "Coal", "", ("Energy",), True),
    ],
)
def test_a_general_feed_is_narrowed_by_its_topics_or_by_whole_words(source, title, summary,
                                                                   categories, kept):
    assert entry_kept(source, title=title, summary=summary, categories=categories) is kept


# ----------------------------------------------------------------------- feeds as published


def test_council_items_are_dated_by_atom_updated_and_only_the_named_topics_are_stored(tmp_path):
    _url, engine = store(tmp_path)
    with Session(engine) as session:
        outcome = poll_source(session, COUNCIL, fetch=FeedsFetcher(), now=NOW)
        session.commit()
        assert (outcome.status, outcome.seen, outcome.new, outcome.filtered) == ("ok", 2, 2, 2)
        sanctions, storage = sorted(_items(session, "eu-council-press"), key=lambda r: r.title)
        assert sanctions.title.startswith("Council adopts new restrictive measures")
        assert sanctions.published_at_utc.replace(tzinfo=UTC) == datetime(
            2026, 12, 9, 11, 10, tzinfo=UTC)
        assert sanctions.url.endswith("/fixture-sanctions-lng/")
        assert sanctions.summary.startswith("The measures cover transhipment of Russian LNG")
        assert sanctions.publisher == "Council of the European Union"
        assert "sanction" in sanctions.event_types and sanctions.countries == ["RU"]
        assert storage.title.startswith("Gas storage")
        # Reading the same feed again changes nothing.
        again = poll_source(session, COUNCIL, fetch=FeedsFetcher(), now=NOW, force=True)
        assert (again.new, again.changed, again.filtered) == (0, 0, 2)


def test_eia_releases_of_one_report_are_separate_items_and_only_gas_ones_are_stored(tmp_path):
    _url, entries = parse_feed((FIXTURES / "eia_whats_new.rss").read_bytes())
    refs = [entry_ref(EIA, entry) for entry in entries]
    assert refs[0] == "http://www.eia.gov/naturalgas/storage/#2026-12-10"
    assert refs[1] == "http://www.eia.gov/naturalgas/storage/#2026-12-03"
    assert refs[-1] == ""  # no date: it cannot be told from the next release
    _url, engine = store(tmp_path)
    with Session(engine) as session:
        outcome = poll_source(session, EIA, fetch=FeedsFetcher(), now=NOW)
        session.commit()
        assert (outcome.status, outcome.new, outcome.changed, outcome.filtered) == ("ok", 3, 0, 1)
        titles = [row.title for row in _items(session, "eia-whats-new")]
        assert titles == ["Weekly Natural Gas Storage Report", "Short-Term Energy Outlook",
                          "Weekly Natural Gas Storage Report"]
        events = (session.query(MarketEventRecord)
                  .filter(MarketEventRecord.event_type == "news.published").count())
        assert events == 3


def test_acer_links_are_read_from_the_title_anchor_and_only_titles_are_kept(tmp_path):
    _url, engine = store(tmp_path)
    with Session(engine) as session:
        outcome = poll_source(session, ACER, fetch=FeedsFetcher(), now=NOW)
        session.commit()
        # ACER regulates power as well: the electricity item is left out.
        assert (outcome.status, outcome.new, outcome.filtered) == ("ok", 2, 1)
        quarterly, tariff = _items(session, "acer-news")
        assert tariff.url == "https://www.acer.europa.eu/news/fixture-gas-tariff-code"
        assert tariff.published_at_utc.replace(tzinfo=UTC) == datetime(
            2026, 10, 21, 8, 50, tzinfo=UTC)
        assert quarterly.url == "https://www.acer.europa.eu/news/fixture-remit-quarterly"
        assert quarterly.published_at_utc.replace(tzinfo=UTC) == datetime(
            2026, 10, 19, 14, 5, tzinfo=UTC)
        assert {tariff.summary, quarterly.summary} <= {"", None}


def test_an_anchor_link_to_another_site_or_scheme_is_dropped():
    feed = (FIXTURES / "acer_news.rss").read_text(encoding="utf-8")
    for href in ("javascript:alert(1)", "data:text/html,x"):
        _lang, entries = parse_feed(feed.replace("/news/fixture-gas-tariff-code", href))
        assert entries[0].url == "" and not entries[0].guid.startswith(("javascript", "data"))


# ------------------------------------------------------------------------- scheduler hook


def test_the_scheduler_polls_each_due_source_and_keeps_to_each_interval(tmp_path):
    _url, engine = store(tmp_path)
    factory = sessionmaker(engine, future=True)
    fetch = FeedsFetcher()
    first = poll_news_if_due(factory, now_utc=NOW, fetch=fetch, environ={})
    assert first["status"] == "ok" and first["stored"] == 10
    assert first["outcomes"] == {"remit-umm": "ok", "govuk-desnz": "ok",
                                 "eu-council-press": "ok", "eia-whats-new": "ok",
                                 "acer-news": "ok"}
    with Session(engine) as session:
        assert session.query(NewsItemRecord).count() == 10
        assert session.query(NewsSourcePollRecord).count() >= 4
    # The hook looks at most every HOOK_EVERY; then each source waits for its own interval.
    assert poll_news_if_due(factory, now_utc=NOW + timedelta(minutes=1), fetch=fetch,
                            environ={}) == {"status": "not_due"}
    calls = len(fetch.calls)
    soon = poll_news_if_due(factory, now_utc=NOW + HOOK_EVERY, fetch=fetch, environ={})
    assert soon["outcomes"] == {"remit-umm": "ok"} and len(fetch.calls) == calls
    later = poll_news_if_due(factory, now_utc=NOW + timedelta(minutes=31), fetch=fetch,
                             environ={})
    assert "eu-council-press" in later["outcomes"] and "eia-whats-new" not in later["outcomes"]
    assert later["stored"] == 0


def test_the_hook_can_be_switched_off_and_one_failing_source_costs_only_itself(tmp_path):
    assert poll_news_if_due(lambda: None, now_utc=NOW, environ={POLL_ENV: "OFF"}) == {
        "status": "off"}
    _url, engine = store(tmp_path)
    factory = sessionmaker(engine, future=True)
    bodies = dict(FeedsFetcher().bodies)
    bodies[COUNCIL.feed_url] = b"<rss><channel><item>"

    inner = FeedsFetcher(bodies)

    def fetch(url, headers):
        if "eia.gov" in url:
            raise OSError("no route")
        return inner(url, headers)

    result = poll_news_if_due(factory, now_utc=NOW, fetch=fetch, environ={})
    assert result["status"] == "ok"
    assert result["outcomes"]["eu-council-press"] == "failed"
    assert result["outcomes"]["eia-whats-new"].startswith("failed")
    assert result["outcomes"]["govuk-desnz"] == "ok" and result["outcomes"]["acer-news"] == "ok"
    with Session(engine) as session:
        assert {row.source_id for row in session.query(NewsItemRecord)} == {
            "govuk-desnz", "acer-news"}

    def broken():
        raise RuntimeError("store unreachable")

    news_ingest._HOOK_STATE.clear()
    down = poll_news_if_due(broken, now_utc=NOW, fetch=fetch, environ={})
    assert down["status"] == "failed" and set(down["outcomes"].values()) == {
        "failed:RuntimeError"}
