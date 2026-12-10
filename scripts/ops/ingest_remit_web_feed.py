"""Collect gas UMMs from an inside-information platform's own web feed (Gassco UMM).

Reads the platform's RSS or Atom feed of urgent market messages in ACER's format (the feed
every inside-information platform publishes, read without a password), maps each message to
the ACER fields, reads them with the REMIT importer's normaliser and stores each version
once. The feed address is the one recorded for the platform
(``domain/observations/remit_platforms``); robots.txt is honoured and nothing is sent but
the request. A feed with no entry is a normal answer: platforms list recent publications.

    python scripts/ops/ingest_remit_web_feed.py --platform GASSCO_UMM          # dry run
    python scripts/ops/ingest_remit_web_feed.py --platform GASSCO_UMM --commit --json
    python scripts/ops/ingest_remit_web_feed.py --platform GASSCO_UMM --file saved_feed.xml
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


def main(argv: list[str] | None = None, *, fetch=None) -> int:
    from eurogas_nexus.domain.observations.remit_platforms import (
        REMIT_PLATFORMS,
        source_reference_for,
    )

    feeds = sorted(key for key, value in REMIT_PLATFORMS.items() if value.messages_feed_url)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--platform", required=True, choices=feeds,
                        help="platform with a recorded messages feed")
    parser.add_argument("--file", type=Path, help="read a saved copy of the feed instead")
    parser.add_argument("--commit", action="store_true", help="write to the runtime database")
    parser.add_argument("--json", action="store_true", help="print a JSON report (scheduler)")
    args = parser.parse_args(argv)
    say = (lambda text: print(text, file=sys.stderr)) if args.json else print

    from eurogas_nexus.domain.observations.remit_umm import (
        UmmParseError,
        current_messages,
        parse_umm_export,
    )
    from eurogas_nexus.ingestion.acer_umm_feed import (
        MAX_FEED_BYTES,
        UmmFeedError,
        acer_messages,
        scan_umm_feed,
    )

    platform = REMIT_PLATFORMS[args.platform]
    key = args.platform.lower()

    def fail(code: str) -> int:
        say(f"refused: {code}")
        if args.json:
            print(json.dumps({"ok": False, "failures": [{"code": code}], "sources": {}}))
        return 1

    now = datetime.now(UTC)
    try:
        reference = source_reference_for(args.platform, f"feed:{now:%Y%m%dT%H%MZ}",
                                         terms_confirmed=False)
    except ValueError as exc:
        say(str(exc))
        return fail("umm_feed_reuse_not_confirmed")

    if args.file is not None:
        try:
            document = args.file.read_bytes()
        except OSError as exc:
            say(f"{args.file}: {exc}")
            return fail("umm_feed_file_unreadable")
    else:
        from eurogas_nexus.application.news_ingest import http_fetch, robots_allows

        if fetch is None:
            def fetch(url, headers):
                return http_fetch(url, headers, max_bytes=MAX_FEED_BYTES)

        allowed, why = robots_allows(fetch, platform.messages_feed_url)
        if not allowed:
            say(f"{platform.name}: {why}")
            return fail("umm_feed_robots_refused")
        result = fetch(platform.messages_feed_url,
                       {"Accept": "application/atom+xml, application/rss+xml, application/xml"})
        if result.status != 200 or result.headers.get("error"):
            say(f"{platform.name}: feed answered status {result.status} "
                f"{result.headers.get('error', '')}".rstrip())
            return fail("umm_feed_too_large" if result.headers.get("error") == "too large"
                        else "umm_feed_unavailable")
        document = result.body

    try:
        scan = scan_umm_feed(document)
    except UmmFeedError as exc:
        say(f"{platform.name}: {exc}")
        return fail(exc.code)
    fields = acer_messages(scan.messages)
    quarantined: list[dict] = []
    try:
        messages = (
            parse_umm_export(json.dumps(fields), source_reference=reference,
                             quarantine=quarantined)
            if fields
            else []
        )
    except UmmParseError as exc:
        say(f"refused: {exc}")
        return fail("umm_feed_unreadable")
    live = current_messages(messages)
    for item in quarantined:
        say(f"quarantined {item['message_id']}: {item['reason']} ({item['detail']})")
    say(
        f"{platform.name}: {scan.entries} feed entries, {len(messages)} unavailability "
        f"versions, {len(live)} current events"
    )
    counts = {"inserted": 0, "updated": 0, "unchanged": 0}
    if args.commit and messages:
        from eurogas_nexus.db.repositories.remit import store_umm_messages
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            counts = store_umm_messages(session, messages, now=now, source_system=args.platform)
            session.commit()
        say(f"stored: {counts}")
    elif not args.commit:
        say("dry run (add --commit to store)")
    # Entries that carried no message this reader recognises: what was read is kept, and the
    # run is reported as failed so the feed's layout is looked at rather than assumed.
    failures = (
        [{"code": "umm_feed_entries_unread", "partial": True, "entries": scan.unread_entries}]
        if scan.unread_entries else []
    )
    if failures:
        say(f"{scan.unread_entries} of {scan.entries} feed entries carried no message in "
            "ACER's format; the feed's layout needs a look")
    if args.json:
        print(json.dumps({
            "ok": not failures,
            "failures": failures,
            "sources": {key: {"records": len(messages), **counts, "revised": 0,
                              "feed_entries": scan.entries}},
            "quarantined": quarantined,
            "attribution": platform.attribution,
        }, sort_keys=True))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
