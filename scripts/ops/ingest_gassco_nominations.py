"""Collect Gassco's aggregated exit nominations for the current gas day from its web feed.

Reads the feed recorded for Gassco (``domain/observations/remit_platforms``), one figure per
exit point of the Norwegian shelf plus Gassco's own total, and stores a figure only when it
is new or differs from the last one held, so the table keeps the day's revisions. robots.txt
is honoured and nothing is sent but the request. An entry that does not read as a nomination
fails the run (what was read is kept), and so does a feed with no entry.

    python scripts/ops/ingest_gassco_nominations.py                      # dry run
    python scripts/ops/ingest_gassco_nominations.py --commit --json
    python scripts/ops/ingest_gassco_nominations.py --file saved_feed.xml
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

PLATFORM = "GASSCO_UMM"
SOURCE_KEY = "gassco_nominations"


def main(argv: list[str] | None = None, *, fetch=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, help="read a saved copy of the feed instead")
    parser.add_argument("--commit", action="store_true", help="write to the runtime database")
    parser.add_argument("--json", action="store_true", help="print a JSON report (scheduler)")
    args = parser.parse_args(argv)
    say = (lambda text: print(text, file=sys.stderr)) if args.json else print

    from eurogas_nexus.domain.observations.remit_platforms import (
        REMIT_PLATFORMS,
        source_reference_for,
    )
    from eurogas_nexus.ingestion.gassco_nominations_feed import (
        MAX_FEED_BYTES,
        NominationsFeedError,
        scan_nominations_feed,
    )

    platform = REMIT_PLATFORMS[PLATFORM]

    def fail(code: str) -> int:
        say(f"refused: {code}")
        if args.json:
            print(json.dumps({"ok": False, "failures": [{"code": code}], "sources": {}}))
        return 1

    now = datetime.now(UTC)
    try:
        reference = source_reference_for(PLATFORM, f"nominations:{now:%Y%m%dT%H%MZ}",
                                         terms_confirmed=False)
    except ValueError as exc:
        say(str(exc))
        return fail("nominations_feed_reuse_not_confirmed")

    if args.file is not None:
        try:
            document = args.file.read_bytes()
        except OSError as exc:
            say(f"{args.file}: {exc}")
            return fail("nominations_feed_file_unreadable")
    else:
        from eurogas_nexus.application.news_ingest import http_fetch, robots_allows

        if fetch is None:
            def fetch(url, headers):
                return http_fetch(url, headers, max_bytes=MAX_FEED_BYTES)

        allowed, why = robots_allows(fetch, platform.nominations_feed_url)
        if not allowed:
            say(f"{platform.name}: {why}")
            return fail("nominations_feed_robots_refused")
        result = fetch(platform.nominations_feed_url,
                       {"Accept": "application/atom+xml, application/xml"})
        if result.status != 200 or result.headers.get("error"):
            say(f"{platform.name}: feed answered status {result.status} "
                f"{result.headers.get('error', '')}".rstrip())
            return fail("nominations_feed_too_large"
                        if result.headers.get("error") == "too large"
                        else "nominations_feed_unavailable")
        document = result.body

    try:
        scan = scan_nominations_feed(document)
    except NominationsFeedError as exc:
        say(f"{platform.name}: {exc}")
        return fail(exc.code)
    if not scan.entries:
        say(f"{platform.name}: the nominations feed has no entry")
        return fail("nominations_feed_empty")
    days = sorted({item.gas_day.isoformat() for item in scan.nominations})
    say(f"{platform.name}: {scan.entries} feed entries, {len(scan.nominations)} nominations "
        f"for gas day {', '.join(days) or 'none'}")
    counts = {"inserted": 0, "revised": 0, "unchanged": 0}
    if args.commit and scan.nominations:
        from eurogas_nexus.application.gassco_nominations import store_exit_nominations
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            counts = store_exit_nominations(session, scan.nominations, now=now,
                                            source_reference=reference)
            session.commit()
        say(f"stored: {counts}")
    elif not args.commit:
        say("dry run (add --commit to store)")
    # Entries that did not read as a nomination: what was read is kept, and the run is
    # reported as failed so the feed's layout is looked at rather than assumed.
    failures = (
        [{"code": "nominations_feed_entries_unread", "partial": True,
          "entries": scan.unread_entries}]
        if scan.unread_entries else []
    )
    if failures:
        say(f"{scan.unread_entries} of {scan.entries} feed entries did not read as an exit "
            "nomination; the feed's layout needs a look")
    if args.json:
        print(json.dumps({
            "ok": not failures,
            "failures": failures,
            "sources": {SOURCE_KEY: {"records": len(scan.nominations), "updated": 0, **counts,
                                     "feed_entries": scan.entries, "gas_days": days}},
            "attribution": platform.attribution,
        }, sort_keys=True))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
