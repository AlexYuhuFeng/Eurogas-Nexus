"""Ingest ENTSO-E power data: day-ahead prices, load and generation by fuel.

Usage:
    python scripts/ops/ingest_power.py --zone NL --zone DE_LU --days 7
    python scripts/ops/ingest_power.py --file saved_a44.xml          # a stored document

The token comes from ENTSOE_SECURITY_TOKEN and is never printed. Without --commit the run
parses and reports what it would store.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from pathlib import Path

from eurogas_nexus.ingestion.entsoe_transparency import (
    BIDDING_ZONES,
    EntsoeParseError,
    fetch_document,
    parse_document,
    request_url,
    resolve_entsoe_token,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--zone", action="append", choices=sorted(BIDDING_ZONES))
    parser.add_argument("--days", type=int, default=2, help="window ending now (default 2)")
    parser.add_argument("--documents", default="A44,A65,A75", help="ENTSO-E document types")
    parser.add_argument("--file", action="append", type=Path, help="parse a stored document")
    parser.add_argument("--commit", action="store_true", help="write to the runtime database")
    parser.add_argument("--json", action="store_true", help="print a JSON report (scheduler)")
    args = parser.parse_args(argv)
    # With --json, progress goes to stderr and stdout carries only the scheduler's report.
    say = (lambda text: print(text, file=sys.stderr)) if args.json else print
    failures = 0

    observations = []
    if args.file:
        for path in args.file:
            observations += parse_document(path.read_bytes(), source_reference=f"file:{path.name}")
    else:
        token = resolve_entsoe_token()
        if not token:
            say("ENTSOE_SECURITY_TOKEN is not set; see docs/operations/POWER_DATA.md")
            return 2
        end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        start = end - timedelta(days=args.days)
        tasks = [
            (zone, doc.strip())
            for zone in (args.zone or ["NL", "DE_LU", "BE", "FR"])
            for doc in args.documents.split(",")
            if doc.strip()
        ]

        def _fetch_one(zone: str, doc: str):
            url = request_url(token, doc, zone, start, end)
            reference = f"entsoe:{doc}:{zone}:{start:%Y%m%d}-{end:%Y%m%d}"
            return reference, parse_document(fetch_document(url), source_reference=reference)

        with ThreadPoolExecutor(max_workers=min(4, max(1, len(tasks)))) as pool:
            futs = {
                pool.submit(_fetch_one, z, d): f"entsoe:{d}:{z}:{start:%Y%m%d}-{end:%Y%m%d}"
                for z, d in tasks
            }
            for fut in as_completed(futs):
                ref = futs[fut]
                try:
                    _ref, parsed = fut.result()
                    observations.extend(parsed)
                except (OSError, EntsoeParseError) as exc:
                    # The URL carries the token, so only the reference is reported.
                    failures += 1
                    say(f"{ref}: {type(exc).__name__}: {str(exc)[:200]}")

    by_metric: dict[tuple[str, str], int] = {}
    for item in observations:
        by_metric[(item.zone, item.metric)] = by_metric.get((item.zone, item.metric), 0) + 1
    for (zone, metric), count in sorted(by_metric.items()):
        say(f"{zone:6} {metric:28} {count:6d}")
    # ONT-02: every zone resolved to its canonical bidding zone, or listed as quarantined.
    from eurogas_nexus.application.identity_resolution import check_identifiers

    identity = check_identifiers("src-entsoe", "bidding_zone", (o.zone for o in observations))
    say(f"identity: {identity['resolved']}/{identity['checked']} zones resolved")
    for item in identity["quarantined"]:
        say(f"quarantined zone {item['identifier']!r}: {item['reason']} ({item['rows']} rows)")
    if not args.commit:
        say(f"{len(observations)} observations parsed; dry run (add --commit to store)")
        return 0

    from eurogas_nexus.db.repositories.power import upsert_power_observations
    from eurogas_nexus.db.session import get_session_factory

    with get_session_factory()() as session:
        counts = upsert_power_observations(session, observations)
        session.commit()
    say(f"stored: {counts}")
    if args.json:
        # A document that failed is a failed run: the scheduler retries it, and freshness shows
        # the gap instead of a partial window passing as complete.
        report = {
            "ok": failures == 0 and bool(observations),
            "sources": {
                "entsoe": {
                    "records": len(observations),
                    "inserted": counts["inserted"],
                    "unchanged": counts["unchanged"],
                    "updated": counts["updated"],
                    # Values a later publication changed; each prior value is kept in
                    # observation_revisions (docs/operations/DATA_REVISIONS.md).
                    "revised": counts["revised"],
                    "identity": identity,
                }
            },
        }
        print(json.dumps(report, sort_keys=True))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
