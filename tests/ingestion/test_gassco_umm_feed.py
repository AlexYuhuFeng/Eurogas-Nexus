"""Gassco UMMs: its web feed in ACER's format reaches the REMIT store through the importer.

``gassco_umm_feed_empty.atom`` is the feed as https://umm.gassco.no/atom.xml answered on
2026-12-10 (no entry). ``gassco_umm_feed.atom`` is constructed: that envelope with three
entries in ACER's published web feed format, identifiers and time offsets written as
Gassco's site writes them, invented assets and figures.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eurogas_nexus.application.news_ingest import FetchResult, sync_remit_items
from eurogas_nexus.application.remit_outages import load_outage_rows
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import NewsItemRecord, RemitUmmRecord
from eurogas_nexus.db.repositories.remit import store_umm_messages
from eurogas_nexus.domain.observations.remit_platforms import (
    REMIT_PLATFORMS,
    platform_attribution,
    source_reference_for,
)
from eurogas_nexus.domain.observations.remit_umm import parse_umm_export
from eurogas_nexus.ingestion.acer_umm_feed import (
    UmmFeedError,
    acer_messages,
    asset_type_for,
    scan_umm_feed,
    split_message_id,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "remit"
FEED = FIXTURES / "gassco_umm_feed.atom"
EMPTY = FIXTURES / "gassco_umm_feed_empty.atom"
SCRIPT = ROOT / "scripts" / "ops" / "ingest_remit_web_feed.py"
NOW = datetime(2026, 12, 10, 6, 30, tzinfo=UTC)
FEED_URL = "https://umm.gassco.no/atom.xml"
REFERENCE = "GASSCO_UMM:terms-confirmed-by-operator:feed:20261210T0630Z"

#: The shape of Gassco's other feed (exit nominations, a figure per entry): not messages.
NOMINATIONS = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Real-time nomination information at umm.gassco.no</title>
  <id>tag:realtime.umm.gassco.no</id>
  <updated>2026-12-10T06:08:10Z</updated>
  <entry>
    <title>Exit Nomination Northpoint (MSm3)</title>
    <author><name>Gassco AS</name></author>
    <id>urn:uuid:00000000-0000-0000-0000-000000000001</id>
    <updated>2026-12-10T06:08:10Z</updated>
    <content>12.3</content>
  </entry>
</feed>"""


def _messages():
    fields = acer_messages(scan_umm_feed(FEED.read_bytes()).messages)
    return parse_umm_export(json.dumps(fields), source_reference=REFERENCE)


def _script():
    spec = importlib.util.spec_from_file_location("ingest_remit_web_feed_script", SCRIPT)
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


def test_padded_identifier_splits_into_message_and_version():
    assert split_message_id("2026-259___________________006") == ("2026-259", 6)
    assert split_message_id("2026-384_001") == ("2026-384", 1)
    assert split_message_id("NOVERSION") == ("NOVERSION", 1)
    assert asset_type_for("Gas production field unavailability") == "production"
    assert asset_type_for("Gas treatment plant unavailability") == "production"
    assert asset_type_for("Offshore pipeline unavailability") == "transmission"
    assert asset_type_for("Other unavailability") == "other"


def test_feed_entries_map_to_the_importers_fields():
    scan = scan_umm_feed(FEED.read_bytes())
    assert (scan.entries, scan.unread_entries, len(scan.messages)) == (3, 0, 3)
    fields = {(item["messageId"], item["version"]): item for item in acer_messages(scan.messages)}
    assert set(fields) == {("2026-901", 1), ("2026-901", 2), ("2026-902", 1)}
    newest = fields[("2026-901", 2)]
    assert newest["affectedAssetName"] == "Northfield A"
    assert newest["affectedAssetType"] == "production"
    assert newest["unitMeasure"] == "MSm3/d" and newest["unavailableCapacity"] == "6.5"
    assert newest["unavailabilityReason"] == (
        "Gas production field unavailability - Yearly maintenance"
    )
    assert newest["marketParticipant"] == "Gassco AS"
    assert fields[("2026-902", 1)]["eventStop"] is None


def test_normalised_versions_keep_the_unit_and_read_offsets_as_utc():
    messages = {(m.message_id, m.version): m for m in _messages()}
    newest = messages[("2026-901", 2)]
    # +0100 on the feed is 08:15 UTC.
    assert newest.published_at_utc == datetime(2026, 12, 9, 8, 15, tzinfo=UTC)
    assert newest.event_start_utc == datetime(2026, 12, 12, 5, 0, tzinfo=UTC)
    assert newest.unit == "MSm3/d" and newest.unavailable_capacity == pytest.approx(6.5)
    assert newest.unavailable_mcm_d == pytest.approx(6.5)
    # No calorific value is assumed for a volume unit.
    assert newest.as_record()["unavailable_gwh_d"] is None
    assert messages[("2026-902", 1)].event_stop_utc is None


def test_an_empty_feed_is_read_and_another_documents_shape_is_not_passed_off_as_read():
    empty = scan_umm_feed(EMPTY.read_bytes())
    assert (empty.entries, empty.unread_entries, empty.messages) == (0, 0, [])
    nominations = scan_umm_feed(NOMINATIONS)
    assert (nominations.entries, nominations.unread_entries, nominations.messages) == (1, 1, [])
    with pytest.raises(UmmFeedError) as page:
        scan_umm_feed(b"<html><body>Terms and conditions</body></html>")
    assert page.value.code == "umm_feed_not_a_feed"
    with pytest.raises(UmmFeedError) as declared:
        scan_umm_feed(b'<!DOCTYPE feed [<!ENTITY x "y">]><feed/>')
    assert declared.value.code == "umm_feed_declaration_refused"


def test_gassco_is_cleared_by_the_firms_own_confirmation_and_others_are_not():
    gassco = REMIT_PLATFORMS["GASSCO_UMM"]
    assert gassco.reuse_confirmed is False and gassco.firm_confirmed_on == "2026-12-10"
    assert gassco.messages_feed_url == FEED_URL
    reference = source_reference_for("GASSCO_UMM", "feed:20261210T0630Z", terms_confirmed=False)
    assert reference == REFERENCE
    assert platform_attribution(reference) == ("GASSCO_UMM", "Source: Gassco")
    for platform_id in ("EEX_TP", "PRISMA_IIP", "OTHER"):
        with pytest.raises(ValueError, match="terms-confirmed"):
            source_reference_for(platform_id, "f.csv", terms_confirmed=False)


def test_stored_under_its_own_system_and_shown_as_outages_and_news():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        first = store_umm_messages(session, _messages(), now=NOW, source_system="GASSCO_UMM")
        again = store_umm_messages(session, _messages(), now=NOW + timedelta(minutes=15),
                                   source_system="GASSCO_UMM")
        session.commit()
        assert first == {"inserted": 3, "updated": 0, "unchanged": 0}
        assert again == {"inserted": 0, "updated": 0, "unchanged": 3}
        rows = {row["event_id"]: row for row in
                load_outage_rows(session, now=NOW, horizon_days=30)}
        assert set(rows) == {"2026-901", "2026-902"}
        assert rows["2026-901"]["version"] == 2
        assert rows["2026-901"]["attribution"] == "Source: Gassco"

        outcome = sync_remit_items(session, now=NOW, vessels=[])
        session.commit()
        assert outcome.new == 2
        items = {item.source_ref: item for item in
                 session.execute(select(NewsItemRecord)).scalars()}
        item = items["2026-901"]
        assert item.publisher == "Gassco AS"
        assert item.title.startswith("Northfield A: planned unavailability")
        # The link is the platform's own page; the publication time is the message's.
        assert item.url == "https://umm.gassco.no/"
        assert item.published_at_utc.replace(tzinfo=UTC) == datetime(2026, 12, 9, 8, 15,
                                                                      tzinfo=UTC)
    engine.dispose()


def test_script_dry_run_commit_and_empty_feed(tmp_path, monkeypatch, capsys):
    url = f"sqlite+pysqlite:///{(tmp_path / 'remit.sqlite').as_posix()}"
    engine = create_engine(url)
    Base.metadata.create_all(engine, tables=[RemitUmmRecord.__table__])
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    module = _script()
    fetch = Fetcher(FEED.read_bytes())

    assert module.main(["--platform", "GASSCO_UMM", "--json"], fetch=fetch) == 0
    dry = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert dry["sources"]["gassco_umm"]["records"] == 3
    assert dry["sources"]["gassco_umm"]["inserted"] == 0
    # robots.txt first, then the recorded feed address and nothing else.
    assert fetch.calls == ["https://umm.gassco.no/robots.txt", FEED_URL]

    assert module.main(["--platform", "GASSCO_UMM", "--commit", "--json"], fetch=fetch) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["ok"] is True and report["attribution"] == "Source: Gassco"
    assert report["sources"]["gassco_umm"] == {
        "records": 3, "inserted": 3, "updated": 0, "unchanged": 0, "revised": 0,
        "feed_entries": 3,
    }
    with Session(engine) as session:
        stored = session.execute(select(RemitUmmRecord)).scalars().all()
        assert {row.source_system for row in stored} == {"GASSCO_UMM"}
        assert {row.source_reference.rsplit(":", 1)[0] for row in stored} == {
            "GASSCO_UMM:terms-confirmed-by-operator:feed"
        }

    # The feed as it answered on 2026-12-10: no entry is a successful run that stores nothing.
    assert module.main(["--platform", "GASSCO_UMM", "--commit", "--json"],
                       fetch=Fetcher(EMPTY.read_bytes())) == 0
    empty = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert empty["ok"] is True and empty["sources"]["gassco_umm"]["records"] == 0
    engine.dispose()


@pytest.mark.parametrize(
    ("fetch", "code"),
    [
        (Fetcher(NOMINATIONS), "umm_feed_entries_unread"),
        (Fetcher(b"<html><body>Accept</body></html>"), "umm_feed_not_a_feed"),
        (Fetcher(b"", status=503), "umm_feed_unavailable"),
        (Fetcher(b"", robots=(200, b"User-agent: *\nDisallow: /\n")), "umm_feed_robots_refused"),
        (Fetcher(b"", robots=(503, b"")), "umm_feed_robots_refused"),
    ],
)
def test_script_fails_with_a_stable_code_rather_than_storing_nothing_quietly(
    fetch, code, capsys
):
    module = _script()
    assert module.main(["--platform", "GASSCO_UMM", "--json"], fetch=fetch) == 1
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["ok"] is False and report["failures"][0]["code"] == code


def test_script_reads_a_saved_copy_and_takes_no_other_address(tmp_path, capsys):
    module = _script()
    assert module.main(["--platform", "GASSCO_UMM", "--file", str(FEED), "--json"]) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["sources"]["gassco_umm"]["records"] == 3
    # Only platforms with a recorded feed are offered, and there is no address argument.
    with pytest.raises(SystemExit):
        module.main(["--platform", "EEX_TP"])
    with pytest.raises(SystemExit):
        module.main(["--platform", "GASSCO_UMM", "--feed-url", "https://example.com/x"])
