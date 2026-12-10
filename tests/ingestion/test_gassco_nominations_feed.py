"""Gassco exit nominations: the web feed is read, stored when a figure changes, and served.

``exit_nominations_feed.atom`` is constructed: the layout https://umm.gassco.no/realTimeAtom.xml
answered on 2026-12-10, with invented figures.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eurogas_nexus.application.gassco_nominations import (
    load_exit_nominations,
    store_exit_nominations,
)
from eurogas_nexus.application.news_ingest import FetchResult
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import GasscoExitNominationRecord
from eurogas_nexus.domain.observations.remit_platforms import REMIT_PLATFORMS
from eurogas_nexus.ingestion.gassco_nominations_feed import (
    NominationsFeedError,
    gas_day_of,
    scan_nominations_feed,
)

ROOT = Path(__file__).resolve().parents[2]
FEED = ROOT / "tests" / "fixtures" / "gassco" / "exit_nominations_feed.atom"
EMPTY = ROOT / "tests" / "fixtures" / "remit" / "gassco_umm_feed_empty.atom"
SCRIPT = ROOT / "scripts" / "ops" / "ingest_gassco_nominations.py"
FEED_URL = "https://umm.gassco.no/realTimeAtom.xml"
REFERENCE = "GASSCO_UMM:terms-confirmed-by-operator:nominations:20261210T0615Z"
PUBLISHED = datetime(2026, 12, 10, 6, 8, 10, tzinfo=UTC)
GAS_DAY = date(2026, 12, 10)


def _feed(*, updated: str = "2026-12-10T06:08:10Z", **figures: str) -> bytes:
    """The fixture with other figures (by exit point) or another publication time."""

    text = FEED.read_text(encoding="utf-8").replace("2026-12-10T06:08:10Z", updated)
    for point, figure in figures.items():
        before, _, after = text.partition(f"<title>Exit Nomination {point} (MSm3)</title>")
        head, _, tail = after.partition("</content>")
        text = (before + f"<title>Exit Nomination {point} (MSm3)</title>"
                + head[: head.rindex("<content>")] + f"<content>{figure}" + "</content>" + tail)
    return text.encode("utf-8")


def _script():
    spec = importlib.util.spec_from_file_location("ingest_gassco_nominations_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Fetcher:
    def __init__(self, body: bytes, *, status: int = 200, robots: tuple[int, bytes] = (404, b"")):
        self.body, self.status, self.robots = body, status, robots
        self.calls: list[str] = []

    def __call__(self, url, headers):
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            return FetchResult(self.robots[0], self.robots[1], {})
        return FetchResult(self.status, self.body, {})


def _engine(tmp_path):
    url = f"sqlite+pysqlite:///{(tmp_path / 'nominations.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine, tables=[GasscoExitNominationRecord.__table__])
    return url, engine


def test_each_entry_is_one_exit_point_with_its_figure_unit_and_publication_time():
    scan = scan_nominations_feed(FEED.read_bytes())
    assert (scan.entries, scan.unread_entries, len(scan.nominations)) == (6, 0, 6)
    by_point = {item.exit_point: item for item in scan.nominations}
    assert set(by_point) == {
        "Dornum", "Emden", "St.Fergus", "Fields Delivering into SEGAL",
        "Other Exit Nominations", "Sum Exit Nominations NCS",
    }
    dornum = by_point["Dornum"]
    assert (dornum.nomination, dornum.value_text, dornum.unit) == (61.5, "61.5", "MSm3")
    assert dornum.published_at_utc == PUBLISHED and dornum.gas_day == GAS_DAY
    # Gassco's own total is marked, so a reader never adds it to the points.
    assert [item.exit_point for item in scan.nominations if item.is_total] == [
        "Sum Exit Nominations NCS"
    ]


@pytest.mark.parametrize(
    ("instant", "gas_day"),
    [
        # Winter: the gas day starts 06:00 CET, 05:00 UTC.
        (datetime(2026, 12, 10, 4, 59, tzinfo=UTC), date(2026, 12, 9)),
        (datetime(2026, 12, 10, 5, 0, tzinfo=UTC), date(2026, 12, 10)),
        # Summer: 06:00 CEST is 04:00 UTC.
        (datetime(2026, 7, 1, 3, 59, tzinfo=UTC), date(2026, 6, 30)),
        (datetime(2026, 7, 1, 4, 0, tzinfo=UTC), date(2026, 7, 1)),
    ],
)
def test_the_gas_day_runs_from_six_in_the_morning_norwegian_time(instant, gas_day):
    assert gas_day_of(instant) == gas_day


def test_an_entry_that_is_not_a_nomination_is_counted_not_guessed_at():
    odd = (
        FEED.read_text(encoding="utf-8")
        .replace("Exit Nomination Emden (MSm3)", "Entry Nomination Emden (MSm3)")
        .replace("<content>4.09</content>", "<content>n/a</content>")
    ).encode("utf-8")
    scan = scan_nominations_feed(odd)
    assert (scan.entries, scan.unread_entries, len(scan.nominations)) == (6, 2, 4)
    # A time with no offset is not read as UTC.
    assert scan_nominations_feed(_feed(updated="2026-12-10T06:08:10")).unread_entries == 6
    # The message feed (no entry) is a feed with nothing in it, not an error.
    assert scan_nominations_feed(EMPTY.read_bytes()).entries == 0


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (b"<html><body>Accept the terms</body></html>", "nominations_feed_not_a_feed"),
        (b"Service unavailable", "nominations_feed_not_xml"),
        (b'<?xml version="1.0"?><!DOCTYPE feed [<!ENTITY x "y">]><feed/>',
         "nominations_feed_declaration_refused"),
        (b"<feed>" + b" " * 1_000_001 + b"</feed>", "nominations_feed_too_large"),
    ],
)
def test_a_document_that_is_not_the_feed_is_refused_with_a_stable_code(document, code):
    with pytest.raises(NominationsFeedError) as raised:
        scan_nominations_feed(document)
    assert raised.value.code == code


def test_a_figure_is_stored_when_new_or_changed_and_the_day_keeps_its_revisions(tmp_path):
    _url, engine = _engine(tmp_path)
    first = scan_nominations_feed(FEED.read_bytes()).nominations
    later = scan_nominations_feed(
        _feed(updated="2026-12-10T09:30:00Z", Dornum="55.0")
    ).nominations
    with Session(engine) as session:
        now = PUBLISHED + timedelta(minutes=5)
        assert store_exit_nominations(session, first, now=now, source_reference=REFERENCE) == {
            "inserted": 6, "revised": 0, "unchanged": 0,
        }
        # The same publication again, and the same figures republished later: nothing new.
        assert store_exit_nominations(session, first, now=now, source_reference=REFERENCE) == {
            "inserted": 0, "revised": 0, "unchanged": 6,
        }
        assert store_exit_nominations(session, later, now=now, source_reference=REFERENCE) == {
            "inserted": 0, "revised": 1, "unchanged": 5,
        }
        # An older publication read after a newer one does not replace it.
        assert store_exit_nominations(session, first, now=now, source_reference=REFERENCE) == {
            "inserted": 0, "revised": 0, "unchanged": 6,
        }
        session.commit()
        stored = session.execute(
            select(GasscoExitNominationRecord)
            .where(GasscoExitNominationRecord.exit_point == "Dornum")
            .order_by(GasscoExitNominationRecord.published_at_utc)
        ).scalars().all()
        assert [(row.nomination, row.value_text) for row in stored] == [
            (61.5, "61.5"), (55.0, "55.0"),
        ]
        assert {row.source_system for row in stored} == {"GASSCO"}
        assert {row.source_reference for row in stored} == {REFERENCE}


def test_the_read_gives_the_latest_figure_what_it_replaced_and_the_day_before(tmp_path):
    _url, engine = _engine(tmp_path)
    with Session(engine) as session:
        now = PUBLISHED
        for document in (
            _feed(updated="2026-12-09T07:00:00Z", Dornum="60.0"),
            FEED.read_bytes(),
            _feed(updated="2026-12-10T09:30:00Z", Dornum="55.0"),
        ):
            store_exit_nominations(session, scan_nominations_feed(document).nominations,
                                   now=now, source_reference=REFERENCE)
        session.commit()
        rows = load_exit_nominations(session)
        # The newest gas day held, exit points by size, Gassco's total last.
        assert {row["gas_day"] for row in rows} == {"2026-12-10"}
        assert [row["exit_point"] for row in rows] == [
            "Emden", "Dornum", "Fields Delivering into SEGAL", "St.Fergus",
            "Other Exit Nominations", "Sum Exit Nominations NCS",
        ]
        assert rows[-1]["is_total"] is True
        dornum = next(row for row in rows if row["exit_point"] == "Dornum")
        assert dornum["nomination"] == 55.0 and dornum["unit"] == "MSm3"
        assert (dornum["previous_nomination"], dornum["change"]) == (61.5, -6.5)
        assert (dornum["previous_day_nomination"], dornum["day_on_day"]) == (60.0, -5.0)
        assert dornum["published_at_utc"] == "2026-12-10T09:30:00+00:00"
        assert dornum["attribution"] == "Source: Gassco"
        # Unchanged today: no replaced figure, and "none" is not 0.
        emden = rows[0]
        assert emden["previous_nomination"] is None and emden["change"] is None
        assert emden["day_on_day"] == 0.0
        # The day before has no day before it held.
        earlier = load_exit_nominations(session, gas_day=date(2026, 12, 9))
        assert {row["previous_day_nomination"] for row in earlier} == {None}
        assert load_exit_nominations(session, gas_day=date(2026, 12, 1)) == []


def test_script_dry_run_then_commit_reads_robots_and_the_recorded_address_only(
    tmp_path, monkeypatch, capsys
):
    url, engine = _engine(tmp_path)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    assert REMIT_PLATFORMS["GASSCO_UMM"].nominations_feed_url == FEED_URL
    module = _script()
    fetch = Fetcher(FEED.read_bytes())

    assert module.main(["--json"], fetch=fetch) == 0
    dry = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert dry["sources"]["gassco_nominations"]["records"] == 6
    assert dry["sources"]["gassco_nominations"]["inserted"] == 0
    assert fetch.calls == ["https://umm.gassco.no/robots.txt", FEED_URL]
    with Session(engine) as session:
        assert session.execute(select(GasscoExitNominationRecord)).first() is None

    assert module.main(["--commit", "--json"], fetch=fetch) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["ok"] is True and report["attribution"] == "Source: Gassco"
    assert report["sources"]["gassco_nominations"] == {
        "records": 6, "inserted": 6, "updated": 0, "revised": 0, "unchanged": 0,
        "feed_entries": 6, "gas_days": ["2026-12-10"],
    }
    with Session(engine) as session:
        stored = session.execute(select(GasscoExitNominationRecord)).scalars().all()
        assert len(stored) == 6
        assert {row.source_reference.rsplit(":", 1)[0] for row in stored} == {
            "GASSCO_UMM:terms-confirmed-by-operator:nominations"
        }

    # An entry that does not read fails the run; what was read is still stored.
    odd = FEED.read_text(encoding="utf-8").replace(
        "<content>58.25</content>", "<content>high</content>"
    ).replace("<content>61.5</content>", "<content>62.0</content>").replace(
        "2026-12-10T06:08:10Z", "2026-12-10T08:00:00Z"
    ).encode("utf-8")
    assert module.main(["--commit", "--json"], fetch=Fetcher(odd)) == 1
    partial = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert partial["ok"] is False
    assert partial["failures"] == [
        {"code": "nominations_feed_entries_unread", "partial": True, "entries": 1}
    ]
    assert partial["sources"]["gassco_nominations"]["revised"] == 1


@pytest.mark.parametrize(
    ("fetch", "code"),
    [
        (Fetcher(b"", status=503), "nominations_feed_unavailable"),
        (Fetcher(FEED.read_bytes(), robots=(200, b"User-agent: *\nDisallow: /\n")),
         "nominations_feed_robots_refused"),
        (Fetcher(b"<html><body>Accept</body></html>"), "nominations_feed_not_a_feed"),
        (Fetcher(EMPTY.read_bytes()), "nominations_feed_empty"),
    ],
)
def test_script_fails_with_a_stable_code_rather_than_storing_nothing_quietly(
    fetch, code, capsys
):
    module = _script()
    assert module.main(["--json"], fetch=fetch) == 1
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["ok"] is False and report["failures"][0]["code"] == code


def test_script_reads_a_saved_copy_and_takes_no_address(tmp_path, capsys):
    module = _script()
    assert module.main(["--file", str(FEED), "--json"]) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["sources"]["gassco_nominations"]["records"] == 6
    assert module.main(["--file", str(tmp_path / "missing.xml"), "--json"]) == 1
    missing = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert missing["failures"][0]["code"] == "nominations_feed_file_unreadable"
    with pytest.raises(SystemExit):
        module.main(["--feed-url", "https://example.com/x"])


def test_the_api_serves_the_gas_days_figures_and_says_when_none_are_held(tmp_path, monkeypatch):
    from eurogas_nexus.api.app import create_app

    url, engine = _engine(tmp_path)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    client = TestClient(create_app(), headers={"X-Eurogas-Api-Key": "test-public-api-token"})

    empty = client.get("/api/physical/exit-nominations")
    assert empty.status_code == 200, empty.text
    assert empty.json()["data"] == [] and empty.json()["meta"]["warnings"]

    with Session(engine) as session:
        store_exit_nominations(session, scan_nominations_feed(FEED.read_bytes()).nominations,
                               now=PUBLISHED, source_reference=REFERENCE)
        session.commit()
    response = client.get("/api/physical/exit-nominations")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["exit_point"] for row in body["data"]][0] == "Dornum"
    assert body["data"][-1]["is_total"] is True and body["data"][-1]["nomination"] == 133.84
    assert body["meta"]["source_references"] == ["runtime-postgresql:gassco_exit_nominations"]
    assert body["meta"]["warnings"] == []
    day = client.get("/api/physical/exit-nominations", params={"gas_day": "2026-12-09"})
    assert day.status_code == 200 and day.json()["data"] == []
    assert client.get("/api/physical/exit-nominations",
                      params={"gas_day": "yesterday"}).status_code == 422
