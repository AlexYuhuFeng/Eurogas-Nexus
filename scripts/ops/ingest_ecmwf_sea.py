#!/usr/bin/env python3
"""Store the ECMWF wind and wave forecast at every LNG terminal's approach point.

Reads the newest published IFS 0p25 run (10u, 10v, swh, mwd, mwp) at the position of each
terminal the product can place and appends it as forecast observations; the Cargo board's MILP
panel turns them into the days a terminal is closed for berthing
(``application/lng_sea_conditions.py``). Idempotent: run it every few hours. ECMWF Open Data is
CC-BY-4.0; the attribution is stored with every value. It creates no schema and no credential.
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", action="store_true", help="persist (default: dry run)")
    parser.add_argument("--json", action="store_true", help="accepted for the scheduler")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    from eurogas_nexus.application.lng_sea_capture import candidate_runs, capture_sea_run
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.ingestion.ecmwf_grib import EcmwfGribDecoder
    from eurogas_nexus.ingestion.ecmwf_open_data import EcmwfOpenDataClient

    url = args.database_url or resolve_database_url()
    if not url:
        print(json.dumps({"status": "error", "code": "DATABASE_URL_REQUIRED"}), file=sys.stderr)
        return 2
    now = datetime.now(UTC)
    session_factory = get_session_factory(database_url=url)
    report: dict = {"status": "no_run_published", "committed": False}
    with EcmwfOpenDataClient() as client, session_factory() as session:
        decoder = EcmwfGribDecoder()
        for run_date, cycle in candidate_runs(now):
            report = capture_sea_run(
                session, client=client, decoder=decoder, run_date=run_date, cycle_hour=cycle,
                now=now,
            )
            if report["fields_stored"]:
                report["status"] = "ok"
                break
        if args.commit and report.get("fields_stored"):
            session.commit()
            report["committed"] = True
        else:
            session.rollback()
    print(json.dumps(report, sort_keys=True, default=str))
    return 0 if report["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
