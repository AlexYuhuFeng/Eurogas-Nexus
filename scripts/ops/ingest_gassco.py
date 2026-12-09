"""Ingest Gassco Norwegian Continental Shelf real-time flows & UMM outages.

Usage:
    python scripts/ops/ingest_gassco.py --file sample_gassco.json --json
    python scripts/ops/ingest_gassco.py --commit --json
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from eurogas_nexus.ingestion.gassco import (
    GASSCO_PUBLIC_FLOWS_URL,
    GasscoParseError,
    parse_gassco_flows,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=GASSCO_PUBLIC_FLOWS_URL, help="Gassco JSON endpoint")
    parser.add_argument("--file", type=Path, help="Read a saved Gassco JSON response")
    parser.add_argument("--commit", action="store_true", help="Write parsed rows to runtime DB")
    parser.add_argument("--json", action="store_true", help="Print JSON report for scheduler")
    args = parser.parse_args(argv)
    say = (lambda text: print(text, file=sys.stderr)) if args.json else print

    try:
        if args.file:
            payload = args.file.read_bytes()
            ref = f"file:{args.file.name}"
        else:
            req = urllib.request.Request(
                args.url,
                headers={"Accept": "application/json", "User-Agent": "EurogasNexus/1.0"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
                payload = resp.read(10 * 1024 * 1024)
            ref = f"gassco:{datetime.now(UTC):%Y%m%dT%H%MZ}"
        points = parse_gassco_flows(payload, source_reference=ref)
    except (OSError, GasscoParseError) as exc:
        say(f"Gassco ingest failed: {exc}")
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "failures": [{"code": "gassco_fetch_failed"}], "sources": {}}
                )
            )
        return 1

    inserted = 0
    if args.commit and points:
        from eurogas_nexus.db.models import FlowObservationRecord
        from eurogas_nexus.db.session import get_session_factory, resolve_database_url

        if not resolve_database_url():
            say("Runtime DB URL missing.")
            return 2
        with get_session_factory()() as session:
            for pt in points:
                obs_id = pt.observation_id()
                if session.get(FlowObservationRecord, obs_id) is None:
                    inserted += 1
                session.merge(
                    FlowObservationRecord(
                        observation_id=obs_id,
                        point_code=pt.terminal,
                        operator_code="GASSCO",
                        direction="entry",
                        value=pt.flow_mwh_d,
                        unit="MWh/d",
                        period_start_utc=pt.observed_at_utc,
                        period_end_utc=pt.observed_at_utc,
                        observed_at_utc=pt.observed_at_utc,
                        source_system="GASSCO",
                        source_reference=pt.source_reference,
                        metadata_json={"hub": pt.hub, "flow_msm3_d": pt.flow_msm3_d},
                    )
                )
            session.commit()

    say(f"Gassco: {len(points)} terminal flow points ({inserted} new)")
    if args.json:
        print(
            json.dumps(
                {
                    "ok": bool(points),
                    "sources": {
                        "GASSCO": {
                            "records": len(points),
                            "inserted": inserted,
                            "unchanged": len(points) - inserted,
                        }
                    },
                },
                sort_keys=True,
            )
        )
    return 0 if points else 1


if __name__ == "__main__":
    sys.exit(main())
