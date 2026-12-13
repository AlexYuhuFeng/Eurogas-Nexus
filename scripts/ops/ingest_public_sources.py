"""Explicit live ingestion for public/source-keyed data sources.

This script is operator-invoked only. It performs live HTTP reads, writes
normalized rows to PostgreSQL, never prints secrets, and archives the raw
provider payload for lineage (raw -> canonical audit trail).

Fail-closed gates (audit item 4): every live source passes the entitlement
check, and export-restricted sources (ENTSOG, GIE, EEX) additionally require a
certification record whose gate allows live; blocked sources are recorded as
failed runs, never silently skipped. An explicitly disabled (or unreadable)
source runtime operation also blocks, and the GIE credential-fetch boundary
refuses an operator-disabled stored credential or disabled source operation
regardless of GIE_API_KEY/GIE_API_KEY_FILE precedence.

ENTSOG and GIE observations append absent natural keys and verify unchanged
keys. A provider revision of a value (same source and natural key, received
later) replaces the current row and appends the replaced version to
``observation_revisions``; any other change is refused. See
``docs/operations/DATA_REVISIONS.md``.
ENTSOG reference replacement requires exhausted, nonempty bounded queries.
Exhaustion proves traversal completion only; snapshot consistency is unproven.

EEX TTF NGP is an explicit ``--source eex-ngp`` route, never part of the
implicit ``all`` set or a scheduler default. It passes the same entitlement,
runtime and licensing-certification gates before the fixed official download,
uses the root-accepted ``EU-CAM-UTC-2025`` delivery-calendar contract with its
RFC0006 citations, persists receipt-bound rows under the same run/audit id, and
enforces the operator's positive record bound. A gate or source refusal is a
structured failure; it never activates the source, overrides certification or
substitutes synthetic/zero rows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy.exc import SQLAlchemyError

from eurogas_nexus.db.models import (
    CapacityObservationRecord,
    FlowObservationRecord,
    FxObservationRecord,
    IngestionRunRecord,
    LngObservationRecord,
    MarketObservationRecord,
    ReferenceFacility,
    ReferenceMarketHub,
    ReferenceNode,
    ReferenceTsoAccessPoint,
    StorageObservationRecord,
)
from eurogas_nexus.db.repositories.audit import record_audit_event
from eurogas_nexus.db.repositories.eex_ngp_persistence import EexNgpPersistenceError
from eurogas_nexus.db.repositories.entsog_observation_persistence import (
    EntsogObservationPersistenceError,
)
from eurogas_nexus.db.repositories.public_ingestion_upsert import (
    GIE_REVISABLE_FIELDS,
    GieRevisionRequiresHistoryError,
    RevisionPolicy,
    upsert_observation_rows,
    upsert_reference_snapshot,
    upsert_revision_safe_observation_rows,
)
from eurogas_nexus.db.session import (
    create_session_factory,
    get_engine,
    redact_database_url,
    resolve_database_url,
)
from eurogas_nexus.domain.market.gas_day import EU_CAM_UTC_CALENDAR
from eurogas_nexus.ingestion.eex_ngp import (
    SOURCE_DATASET as EEX_NGP_SOURCE_DATASET,
)
from eurogas_nexus.ingestion.eex_ngp import (
    SOURCE_REFERENCE as EEX_NGP_SOURCE_REFERENCE,
)
from eurogas_nexus.ingestion.eex_ngp import (
    EexNgpGasDayCalendarContract,
    EexNgpParseError,
)
from eurogas_nexus.ingestion.eex_ngp_ingestion import (
    EexNgpIngestionError,
    persist_eex_ngp_capture,
)
from eurogas_nexus.ingestion.eex_public_download import (
    EexPublicDownloadError,
    fetch_eex_public_capture,
)
from eurogas_nexus.ingestion.entsog_ingestion import (
    EntsogIngestionError,
    archive_entsog_pages,
    persist_entsog_observations,
    persist_entsog_reference,
)
from eurogas_nexus.ingestion.entsog_scope import validate_entsog_point_directions
from eurogas_nexus.ingestion.entsog_tariffs import persist_entsog_tariffs, read_points
from eurogas_nexus.ingestion.entsog_transport import (
    ENTSOG_DATASET_MAX_PAGE_SIZE,
    EntsogFetchResult,
    EntsogTransportError,
    fetch_entsog_dataset,
)
from eurogas_nexus.ingestion.entsog_window import EntsogWindowPolicy
from eurogas_nexus.ingestion.gie_transport import (
    GIE_SOURCE_ID,
    GieApiKey,
    GieProduct,
    GieTransportError,
    fetch_gie_product,
    resolve_gie_runtime_api_key,
)
from eurogas_nexus.ingestion.public_sources import (
    ecb_fx_observations_from_xml,
    ecb_market_observations_from_xml,
    gie_lng_observations_from_json,
    gie_storage_observations_from_json,
    reconcile_hub_codes,
)
from eurogas_nexus.reference_data.network_bundle import load_bundle

# Sources that are export-restricted and therefore require certification
# before live ingestion (ECB public reference rates are fully public).
CERTIFICATION_REQUIRED_SOURCES = frozenset(
    {"ENTSOG", "GIE", "GIE-AGSI", "GIE-ALSI", "EEX"}
)
# Raw payloads larger than this are not archived (warning only).
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024

#: The implicit ``--source all`` set. EEX NGP is deliberately absent: it must be
#: named explicitly so a routine all-source run cannot start a licensed download.
DEFAULT_SOURCE_SELECTION = frozenset(
    {
        "ecb",
        "entsog",
        "entsog-capacity",
        "entsog-reference",
        "gie-agsi",
        "gie-alsi",
    }
)
EEX_NGP_SOURCE_NAME = "EEX-NGP"

#: Explicit registered source ids for the run names this CLI writes. This is a
#: declared alias table, never a naming heuristic: a name that is not listed
#: keeps the historical blank ``source_id`` instead of inventing an id.
RUN_SOURCE_ID_BY_SOURCE_NAME = {
    "ECB": "src-ecb",
    "ENTSOG": "src-entsog",
    "ENTSOG-capacity": "src-entsog",
    "ENTSOG-reference": "src-entsog",
    "ENTSOG-tariffs": "src-entsog",
    "GIE": "src-gie",
    "GIE-AGSI": "src-gie",
    "GIE-ALSI": "src-gie",
    "EEX-NGP": "src-eex",
}
#: Only the EEX NGP dataset is known to this CLI; an unlisted dataset stays blank.
RUN_DATASET_BY_SOURCE_NAME = {
    "EEX-NGP": EEX_NGP_SOURCE_DATASET,
}

EEX_NGP_CALENDAR_EVIDENCE = (
    "RFC-0006 accepted source-to-calendar evidence: EEX Index Description v25 "
    "sections 1 and 2.5 "
    "(https://www.eex.com/fileadmin/EEX/Downloads/Trading/Indices/"
    "Index_Description_v25_clean.pdf) and EEX Contract Specifications 0105a "
    "section 1.2.3 "
    "(https://www.eex.com/fileadmin/EEX/Downloads/Rules/Contract_Specifications/"
    "20261002_EEX_Contract_Spezifications_0105a_E_FINAL.pdf) place the NGP "
    "delivery day at 06:00 Europe/Berlin, represented by EU-CAM-UTC-2025. This "
    "is evidence citation only; it does not certify rights, set a publication "
    "clock or activate the source."
)

ECB_DAILY_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
#: The ECB's last 90 business days in the same XML shape. Prices close on the previous gas
#: day, so a store holding only today's file has no rate on or before a close and every
#: GBP or USD conversion refuses; a first run or a catch-up loads the window instead.
ECB_HISTORY_90D_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
ENTSOG_OPERATIONAL_URL = "https://transparency.entsog.eu/api/v1/operationaldatas"
ENTSOG_CONNECTION_POINTS_URL = "https://transparency.entsog.eu/api/v1/connectionpoints"
ENTSOG_OPERATOR_POINT_DIRECTIONS_URL = (
    "https://transparency.entsog.eu/api/v1/operatorpointdirections"
)
GIE_AGSI_EU_URL = "https://agsi.gie.eu/api"
GIE_ALSI_EU_URL = "https://alsi.gie.eu/api"
GIE_AGSI_PRODUCT = GieProduct.agsi(GIE_AGSI_EU_URL)
GIE_ALSI_PRODUCT = GieProduct.alsi(GIE_ALSI_EU_URL)
ENTSOG_CAPACITY_INDICATORS = (
    "Firm Technical",
    "Firm Booked",
    "Interruptible Booked",
    "Nomination",
)


def main() -> int:
    """    Run public-source ingestion for registered, certified sources."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        choices=(
            "all",
            "ecb",
            "entsog",
            "entsog-capacity",
            "entsog-reference",
            "entsog-tariffs",
            "gie-agsi",
            "gie-alsi",
            "eex-ngp",
        ),
        action="append",
        default=[],
        help=(
            "Source to ingest. May be repeated. Default: the six existing public-source "
            "routes; EEX NGP is never implicit and must be named explicitly."
        ),
    )
    parser.add_argument(
        "--ecb-history",
        action="store_true",
        help=(
            "Load the ECB's last 90 business days of reference rates instead of only the "
            "latest day (a first run or a catch-up after a pause)."
        ),
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Bounded record limit per source (EEX NGP requires a positive integer).",
    )
    parser.add_argument(
        "--entsog-from", help="Explicit ENTSOG observation query date (YYYY-MM-DD)."
    )
    parser.add_argument("--entsog-to", help="Explicit ENTSOG observation query date (YYYY-MM-DD).")
    parser.add_argument("--entsog-lookback-gas-days", type=int)
    parser.add_argument(
        "--entsog-window-anchor", help="Aware rolling run timestamp; frozen across retries."
    )
    parser.add_argument("--entsog-page-size", type=int, default=100)
    parser.add_argument("--entsog-max-pages", type=int, default=50)
    parser.add_argument(
        "--entsog-tariffs-max-age-hours",
        type=float,
        default=None,
        help="Skip each point whose ENTSOG tariff read is archived within this many hours "
        "(tariffs change once a period; a scheduler refreshes them at most daily, and a "
        "stopped run resumes at the first point it had not read).",
    )
    parser.add_argument(
        "--entsog-tariff-point",
        action="append",
        default=None,
        metavar="POINT_KEY",
        help="Read ENTSOG tariffs for this point only (repeatable); default: every point the "
        "tariff register covers (entsog_tariffs.read_points).",
    )
    parser.add_argument(
        "--entsog-pace-seconds",
        type=float,
        default=ENTSOG_TARIFF_MIN_PACE_SECONDS,
        help="Seconds between two ENTSOG tariff queries (at least 2).",
    )
    parser.add_argument(
        "--entsog-reference-max-age-hours",
        type=float,
        default=None,
        help="Skip the ENTSOG reference read when a complete one succeeded within this many "
        "hours (the network changes rarely; a scheduler refreshes it at most daily).",
    )
    parser.add_argument(
        "--gie-country",
        action="append",
        default=None,
        metavar="CC",
        help="Also read this country's AGSI/ALSI series (repeatable); 'nwe' adds the "
        "north-west Europe balance countries. A product GIE does not publish for a country "
        "(GB; LU; DK LNG) is not requested. Default: the Europe total only.",
    )
    parser.add_argument(
        "--gie-from",
        type=date.fromisoformat,
        default=None,
        metavar="YYYY-MM-DD",
        help="First gas day of a GIE window (with --gie-to): the provider's from/to filter, "
        "for a bounded history backfill (scripts/ops/backfill_gie_history.py).",
    )
    parser.add_argument("--gie-to", type=date.fromisoformat, default=None, metavar="YYYY-MM-DD")
    parser.add_argument(
        "--gie-skip-total",
        action="store_true",
        help="Read only the --gie-country series, not the Europe total (a backfill reads "
        "each series in its own window).",
    )
    parser.add_argument(
        "--entsog-point-direction",
        action="append",
        default=[],
        metavar="POINT_DIRECTION",
        help=(
            "Explicit ENTSOG operational point direction (repeatable or "
            "comma-separated; each value must end with entry or exit). Applies "
            "only to flow/capacity observations, never topology reference data."
        ),
    )
    parser.add_argument("--json", action="store_true", help="Print a JSON report.")
    args = parser.parse_args()
    try:
        args.entsog_point_direction = _validate_entsog_point_directions(
            args.entsog_point_direction
        )
    except ValueError as exc:
        parser.error(f"invalid --entsog-point-direction: {exc}")

    if (args.gie_from is None) != (args.gie_to is None):
        parser.error("--gie-from and --gie-to go together")
    if args.gie_from is not None and args.gie_to < args.gie_from:
        parser.error("--gie-to must not be before --gie-from")
    selected = _resolve_selected_sources(args.source)
    if "eex-ngp" in selected and _positive_int(args.limit) is None:
        # The EEX bound is validated before database resolution and before any
        # transport, so an invalid operator limit cannot trigger a download.
        return _emit(
            {
                "ok": False,
                "sources": {},
                "warnings": [
                    "EEX NGP requires a positive integer --limit; no download was attempted."
                ],
                "failures": [
                    {
                        "source": EEX_NGP_SOURCE_NAME,
                        "code": "eex_ngp_invalid_record_limit",
                    }
                ],
            },
            as_json=args.json,
        )

    database_url = resolve_database_url()
    if not database_url:
        return _emit({"ok": False, "error": "Database URL is missing."}, as_json=args.json)

    engine = None
    session_factory = None
    started = datetime.now(UTC)
    if args.entsog_lookback_gas_days is not None and args.entsog_window_anchor is None:
        args.entsog_window_anchor = started.isoformat()
    report: dict[str, Any] = {
        "ok": False,
        "redacted_database_url": redact_database_url(database_url),
        "sources": {},
        "warnings": [],
        "failures": [],
    }
    try:
        engine = get_engine(database_url)
        session_factory = create_session_factory(engine)
        with session_factory() as gate_session:
            gate_families = (
                ("ECB", {"ecb"}),
                ("ENTSOG", {"entsog", "entsog-capacity", "entsog-reference", "entsog-tariffs"}),
                ("GIE", {"gie-agsi", "gie-alsi"}),
                ("EEX", {"eex-ngp"}),
            )
            for family, names in gate_families:
                if not selected & names:
                    continue
                blockers = _gate_blockers(gate_session, family)
                if blockers:
                    run_name = EEX_NGP_SOURCE_NAME if family == "EEX" else family
                    _record_run(
                        gate_session,
                        run_name,
                        "failed",
                        started,
                        0,
                        "gate:" + ",".join(blockers),
                    )
                    report["warnings"].append(
                        f"{run_name} live ingestion blocked (fail-closed): "
                        + ",".join(blockers)
                    )
                    if family == "EEX":
                        # The EEX route is opt-in, so its refusal must surface as a
                        # structured failure and a nonzero exit -- not a warning that
                        # reads like a successful all-source pass.
                        code = "eex_gate_blocked"
                        report["sources"][run_name] = {
                            "records": 0,
                            "status": "failed",
                            "code": code,
                        }
                        report["failures"].append(
                            {"source": run_name, "code": code}
                        )
                    else:
                        # A source that ingested nothing because its gate refused is a
                        # failed run (it is recorded as one above). Reporting ok with no
                        # rows read like success on the first live run (2026-11-12).
                        report["failures"].append(
                            {
                                "source": run_name,
                                "code": "source_gate_blocked",
                                "reason": ",".join(blockers),
                            }
                        )
                    selected -= names
            gate_session.commit()
        gie_key: str | None = None
        if selected & {"gie-agsi", "gie-alsi"}:
            failure_code = "gie_credential_missing"
            try:
                resolved_key = _resolve_gie_api_key(session_factory)
            except GieTransportError as exc:
                resolved_key = None
                failure_code = exc.code
                report["failures"].append({"source": "GIE", "code": exc.code})
                report["warnings"].append(
                    f"GIE credential configuration failed ({exc.code}); AGSI/ALSI were "
                    "not fetched and no synthetic data was substituted."
                )
            if resolved_key is None:
                if failure_code == "gie_credential_missing":
                    report["failures"].append({"source": "GIE", "code": failure_code})
                    report["warnings"].append(
                        "GIE key missing; AGSI/ALSI ingestion failed explicitly."
                    )
                with session_factory() as failure_session:
                    for blocked_name in ("GIE-AGSI", "GIE-ALSI"):
                        _record_run(
                            failure_session,
                            blocked_name,
                            "failed",
                            started,
                            0,
                            f"credential:{failure_code}",
                        )
                    failure_session.commit()
                selected -= {"gie-agsi", "gie-alsi"}
            else:
                gie_key = resolved_key.value

        with httpx.Client(
            timeout=30.0,
            follow_redirects=True,
            headers={"User-Agent": "EurogasNexus/0.5 preview public-source-ingestion"},
        ) as client:
            with session_factory() as session:
                if "ecb" in selected:
                    ecb_url = ECB_HISTORY_90D_URL if args.ecb_history else ECB_DAILY_URL
                    xml_text = _fetch_text(client, ecb_url)
                    _archive_raw_payload(
                        session,
                        source_system="ECB",
                        dataset="fx-reference-rates",
                        source_reference=(
                            "ecb-eurofxref-hist-90d" if args.ecb_history else "ecb-eurofxref-daily"
                        ),
                        payload_text=xml_text,
                        record_count=0,
                        received_at=started,
                    )
                    rows = ecb_market_observations_from_xml(
                        xml_text,
                        currencies={"USD", "GBP", "CHF", "NOK", "DKK", "PLN"},
                    )
                    fx_rows = ecb_fx_observations_from_xml(
                        xml_text,
                        currencies={"USD", "GBP", "CHF", "NOK", "DKK", "PLN"},
                    )
                    if not rows and not fx_rows:
                        _record_run(session, "ECB", "failed", started, 0, "empty_response")
                        report["warnings"].append("ECB returned no observations.")
                    else:
                        run_id = _new_run_id("ECB")
                        rows = _stamp_lineage(
                            rows, run_id=run_id, adapter_version="public-source-ingestor/1"
                        )
                        fx_rows = _stamp_lineage(
                            fx_rows, run_id=run_id, adapter_version="public-source-ingestor/1"
                        )
                        upsert_observation_rows(session, MarketObservationRecord, rows)
                        upsert_observation_rows(session, FxObservationRecord, fx_rows)
                        _record_run(
                            session,
                            "ECB",
                            "succeeded",
                            started,
                            len(rows) + len(fx_rows),
                            "ecb-eurofxref-daily",
                            run_id=run_id,
                        )
                        report["sources"]["ECB"] = {
                            "records": len(rows) + len(fx_rows),
                            "dataset": "fx-reference-rates",
                        }
                    # Release the audit-chain advisory lock (SEAL_LOCK_KEY) before starting
                    # subsequent provider HTTP calls so concurrent API logins/writes never block.
                    session.commit()

                for entsog_route in (
                    "entsog-reference",
                    "entsog-tariffs",
                    "entsog",
                    "entsog-capacity",
                ):
                    if entsog_route in selected:
                        _ingest_entsog_source(
                            client, session, route=entsog_route, args=args,
                            started=started, report=report,
                            point_directions=args.entsog_point_direction,
                        )
                        session.commit()

                if selected & {"gie-agsi", "gie-alsi"}:
                    for skipped in _gie_unpublished(getattr(args, "gie_country", None)):
                        report["warnings"].append(
                            f"{skipped} not requested: GIE publishes no such series."
                        )
                for gie_route, gie_product, source_name in _gie_plan(
                    getattr(args, "gie_country", None),
                    window=(
                        (args.gie_from, args.gie_to)
                        if getattr(args, "gie_from", None) is not None
                        else None
                    ),
                    skip_total=bool(getattr(args, "gie_skip_total", False)),
                ):
                    if gie_route not in selected:
                        continue
                    try:
                        gie_result = fetch_gie_product(
                            client,
                            product=gie_product,
                            api_key=gie_key or "",
                            max_records=args.limit,
                        )
                    except GieTransportError as exc:
                        # Explicit failure: a missing credential, a 401/403/429, a
                        # timeout, an empty/malformed/truncated/mismatched response
                        # or an inconsistent page sequence. Synthetic data is never
                        # substituted.
                        _record_run(
                            session,
                            source_name,
                            "failed",
                            started,
                            0,
                            f"transport:{exc.code}",
                        )
                        report["failures"].append(
                            {"source": source_name, "code": exc.code}
                        )
                        report["warnings"].append(
                            f"{source_name} fetch failed explicitly ({exc.code}); "
                            "no synthetic data was substituted."
                        )
                        session.commit()
                        continue

                    model = (
                        StorageObservationRecord
                        if gie_product.product == "AGSI"
                        else LngObservationRecord
                    )
                    report["sources"][source_name] = {
                        "records": 0,
                        "dataset": gie_product.product,
                        "pages_fetched": len(gie_result.pages),
                        "provider_last_page": gie_result.provider_last_page,
                        "page_size": gie_result.page_size,
                        "pages_allowed": gie_result.pages_allowed,
                        "record_capacity": gie_result.record_capacity,
                        "operator_record_budget": gie_result.budget_records,
                        "complete": gie_result.complete,
                        "stop_reason": gie_result.stop_reason,
                        "partial_reason": gie_result.partial_reason,
                    }
                    if not gie_result.complete:
                        report["warnings"].append(
                            f"{source_name} fetched {len(gie_result.pages)} of "
                            f"{gie_result.provider_last_page} provider pages within the "
                            f"operator budget ({gie_result.budget_records} records, "
                            f"capacity {gie_result.record_capacity}); this is an honest "
                            "bounded partial result, not full history."
                        )

                    persist_outcome = _persist_gie_product(
                        session,
                        product=gie_product,
                        source_name=source_name,
                        gie_result=gie_result,
                        model=model,
                        started=started,
                    )
                    report["sources"][source_name].update(persist_outcome["counts"])
                    if persist_outcome["failure"] is not None:
                        report["failures"].append(persist_outcome["failure"])
                        report["warnings"].append(persist_outcome["warning"])
                    session.commit()

                session.commit()

        if "eex-ngp" in selected:
            _ingest_eex_source(
                session_factory,
                started=started,
                max_records=args.limit,
                report=report,
            )

        # ONT-02: after the write, every ENTSOG and GIE identifier in the store resolved
        # through source_entity_mappings, or listed as quarantined. Read-only; it never
        # fails the run.
        if any(source.startswith(("entsog", "gie")) for source in selected):
            report["identity"] = _identity_summary(session_factory)
        report["ok"] = not report["failures"]
        return _emit(report, as_json=args.json)
    except (httpx.HTTPError, SQLAlchemyError, ValueError, RuntimeError) as exc:
        report["error"] = exc.__class__.__name__
        if session_factory is not None:
            failed_sources = set()
            for source in selected:
                if source == "ecb":
                    failed_sources.add("ECB")
                elif source.startswith("entsog"):
                    failed_sources.add("ENTSOG")
                elif source.startswith("gie"):
                    failed_sources.add("GIE")
                elif source == "eex-ngp":
                    failed_sources.add(EEX_NGP_SOURCE_NAME)
            try:
                with session_factory() as session:
                    for source_name in failed_sources:
                        _record_run(
                            session,
                            source_name,
                            "failed",
                            started,
                            0,
                            f"public-source-{exc.__class__.__name__}",
                        )
                    session.commit()
            except SQLAlchemyError:
                pass
        return _emit(report, as_json=args.json)
    finally:
        if engine is not None:
            engine.dispose()


def _fetch_text(client: httpx.Client, url: str) -> str:
    try:
        response = _get_with_retry(client, url)
        response.raise_for_status()
        return response.text
    except httpx.HTTPError:
        if url not in (ECB_DAILY_URL, ECB_HISTORY_90D_URL) or os.name != "nt":
            raise
        return _fetch_text_with_powershell(url)


def _fetch_text_with_powershell(url: str) -> str:
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            (
                "$ProgressPreference='SilentlyContinue'; "
                f"(Invoke-WebRequest -Uri '{url}' -UseBasicParsing -TimeoutSec 30).Content"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return completed.stdout


def _fetch_json(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = _get_with_retry(client, url, params=params, headers=headers)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Provider response was not a JSON object.")
    return payload


def _gate_blockers(session, source_system: str) -> list[str]:
    """Return fail-closed gate blockers for a live source (audit item 4).

    Entitlement is checked for every source; export-restricted sources
    (ENTSOG, GIE, EEX) additionally require a certification record whose gate
    allows live ingestion. An explicit operator disable of the source's runtime
    operation also blocks, and an unreadable runtime state is never treated as a
    confirmed permit. Any blocker means the source must not be fetched.
    """

    from eurogas_nexus.governance.entitlement import (
        KNOWN_ENTITLED_SYSTEMS_V1,
        entitlement_check,
    )

    blockers: list[str] = []
    decision = entitlement_check(
        source_system,
        known_entitled_systems=KNOWN_ENTITLED_SYSTEMS_V1,
    )
    if not decision.granted:
        blockers.append(f"entitlement:{decision.scope.value}")
        return blockers

    blockers.extend(_source_runtime_blockers(session, source_system))

    if source_system not in CERTIFICATION_REQUIRED_SOURCES:
        return blockers

    from eurogas_nexus.db.repositories.certification import latest_certification
    from eurogas_nexus.domain.ingestion.certification import certification_gate

    certification = latest_certification(session, source_system)
    gate = certification_gate(
        source_system,
        stage=(certification or {}).get("stage", "unverified"),
        checks=(certification or {}).get("checks"),
    )
    if gate.allows_live:
        return blockers
    from eurogas_nexus.domain.ingestion.source_approval import (
        NOT_APPROVED_CODE,
        approval_required,
        is_approved,
    )

    if approval_required(source_system):
        if not is_approved(certification):
            # Nothing reads a public source an administrator has not approved (Admin ->
            # Connectors, or scripts/ops/approve_public_source.py). The stable code is what
            # the run row, the Source Center and Data feeds show.
            blockers.append(NOT_APPROVED_CODE)
            return blockers
        from eurogas_nexus.application.public_source_approval import (
            ensure_approved_source_validated,
        )

        # Approved, not validated yet (the key arrived after the approval, or an upstream
        # failure): the bounded live validation runs now, under the approver's record.
        try:
            if ensure_approved_source_validated(session, source_system):
                session.flush()
                return blockers
        except Exception as exc:  # noqa: BLE001 - a failed validation is a blocker, not a crash
            blockers.append(f"live_validation_failed:{exc.__class__.__name__}")
            return blockers
        blockers.append(f"certification:{gate.reason}")
        return blockers
    blockers.append(f"certification:{gate.reason}")
    return blockers


#: Registry id of the runtime operation that owns each fail-closed gate family.
SOURCE_RUNTIME_ID_BY_FAMILY = {
    "ECB": "src-ecb",
    "ENTSOG": "src-entsog",
    "GIE": GIE_SOURCE_ID,
    "EEX": "src-eex",
}


def _source_runtime_blockers(session, source_system: str) -> list[str]:
    """Return the fail-closed operator runtime state for one source family.

    An explicit operator disable blocks the live entry. An unreadable runtime
    state is also blocked -- with its own code -- because an unknown state is not
    a confirmed permit. An absent state row is *no override* and does not block.
    """

    source_id = SOURCE_RUNTIME_ID_BY_FAMILY.get(source_system)
    if source_id is None:
        return []
    try:
        from eurogas_nexus.db.models import SourceRuntimeStateRecord

        row = (
            session.query(SourceRuntimeStateRecord)
            .filter(SourceRuntimeStateRecord.source_id == source_id)
            .one_or_none()
        )
    except Exception:  # noqa: BLE001 - an unreadable state must not read as consent
        return ["source_state_unreadable"]
    if row is None:
        return []
    return [] if bool(row.enabled) else ["source_operation_disabled"]


def _archive_raw_payload(
    session,
    *,
    source_system: str,
    dataset: str,
    source_reference: str,
    payload_text: str | None = None,
    payload_json: dict | None = None,
    record_count: int = 0,
    received_at: datetime,
) -> dict[str, str] | None:
    """Archive one raw provider payload for raw -> canonical lineage.

    Oversized payloads are skipped with a printed warning (never truncated), and
    an empty payload is not archived at all; both cases return ``None``. A
    successful archive returns its exact safe identity (``archive_id`` and
    ``payload_sha256``) so a caller can stamp the precise archive link on the
    normalized rows it writes. The identity is never provider content.
    """

    from eurogas_nexus.db.repositories.raw_archive import archive_raw_payload

    if payload_text is not None:
        serialized = payload_text.encode("utf-8")
        digest = hashlib.sha256(serialized).hexdigest()
        size = len(serialized)
    elif payload_json is not None:
        serialized = json.dumps(payload_json, ensure_ascii=False, sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(serialized).hexdigest()
        size = len(serialized)
    else:
        return None
    if size > MAX_ARCHIVE_BYTES:
        print(
            f"raw payload archive skipped (>{MAX_ARCHIVE_BYTES} bytes): "
            f"{source_system}/{dataset}"
        )
        return None
    archive_id = f"raw-{uuid.uuid4().hex[:20]}"
    archive_raw_payload(
        session,
        archive_id=archive_id,
        source_system=source_system,
        dataset=dataset,
        source_reference=source_reference,
        payload_text=payload_text,
        payload_json=payload_json,
        payload_sha256=digest,
        record_count=record_count,
        received_at_utc=received_at,
    )
    return {"archive_id": archive_id, "payload_sha256": digest}


def _get_with_retry(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    attempts: int = 3,
) -> httpx.Response:
    """GET with backoff retry on transport errors AND 429/5xx responses.

    ``Retry-After`` (seconds or HTTP-date) is honored when present; otherwise
    the backoff is ``1.5 * (attempt + 1)`` seconds.
    """

    last_error: httpx.HTTPError | None = None
    for attempt in range(attempts):
        try:
            response = client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt == attempts - 1:
                break
            time.sleep(1.5 * (attempt + 1))
            continue
        if response.status_code not in {429, 500, 502, 503, 504}:
            return response
        if attempt == attempts - 1:
            return response
        time.sleep(_retry_delay_seconds(response, attempt))
    assert last_error is not None
    raise last_error


def _retry_delay_seconds(response: httpx.Response, attempt: int) -> float:
    """Return the retry delay honoring ``Retry-After`` when available."""

    retry_after = response.headers.get("retry-after", "").strip()
    if retry_after.isdigit():
        return min(float(retry_after), 30.0)
    if retry_after:
        try:
            from email.utils import parsedate_to_datetime

            target = parsedate_to_datetime(retry_after)
            if target is not None:
                delay = (target - datetime.now(UTC)).total_seconds()
                if delay > 0:
                    return min(delay, 30.0)
        except (TypeError, ValueError):
            pass
    return 1.5 * (attempt + 1)


def _resolve_gie_api_key(session_factory) -> GieApiKey | None:
    """Resolve the GIE credential with the operator state enforced at fetch time.

    Precedence is deterministic and owned by the transport resolver: env, then
    secret file, then encrypted store. The same runtime path also reads the
    stored credential status and the GIE source runtime state through
    :func:`resolve_gie_runtime_api_key`, so an operator-disabled stored credential
    or an explicitly disabled source operation cannot be silently re-enabled by
    ``GIE_API_KEY``/``GIE_API_KEY_FILE``. A configured but unreadable
    ``GIE_API_KEY_FILE`` raises rather than falling through to another source, and
    an unreadable operator state fails closed with a stable code instead of being
    reported as a confirmed permit.
    """

    return resolve_gie_runtime_api_key(session_factory=session_factory)


def _resolve_gie_key(session_factory) -> str | None:
    """Backward-compatible accessor returning only the resolved key value."""

    resolved = _resolve_gie_api_key(session_factory)
    return resolved.value if resolved is not None else None


_validate_entsog_point_directions = validate_entsog_point_directions


def _resolve_selected_sources(values) -> set[str]:
    """Expand ``all`` without dropping any explicitly named route.

    ``all`` alone keeps the historical six-source set. EEX NGP is never added
    implicitly; ``--source all --source eex-ngp`` keeps the explicit EEX route
    while the other providers retain their existing defaults.
    """

    explicit = set(values or ())
    if not explicit:
        return set(DEFAULT_SOURCE_SELECTION)
    selected = set(explicit)
    if "all" in selected:
        selected.discard("all")
        selected |= DEFAULT_SOURCE_SELECTION
    return selected


def _positive_int(value: object) -> int | None:
    """Return a positive integer (never a bool), else ``None``."""

    if type(value) is not int or value <= 0:
        return None
    return value


def _eex_ngp_calendar_contract() -> EexNgpGasDayCalendarContract:
    """Construct the root-accepted delivery-calendar contract explicitly.

    The RFC0006 source chain is cited as evidence, not as a default calendar or
    a rights claim. No publication clock is supplied or inferred.
    """

    return EexNgpGasDayCalendarContract(
        calendar_id=EU_CAM_UTC_CALENDAR,
        evidence=EEX_NGP_CALENDAR_EVIDENCE,
    )


def _safe_eex_error_code(error: Exception, *, fallback: str) -> str:
    """Return only a stable code-shaped error id, never a message or payload."""

    code = getattr(error, "code", None)
    if (
        isinstance(code, str)
        and code
        and all(
            character.islower() or character.isdigit() or character == "_"
            for character in code
        )
    ):
        return code
    return fallback


def _record_eex_failure_run(
    session_factory,
    *,
    started: datetime,
    run_id: str,
    code: str,
    report: dict[str, Any],
) -> None:
    """Record a fetch-side EEX failure in its own transaction (no raw archive yet)."""

    try:
        with session_factory() as session:
            _record_run(
                session,
                EEX_NGP_SOURCE_NAME,
                "failed",
                started,
                0,
                f"eex:{code}",
                run_id=run_id,
            )
            session.commit()
    except SQLAlchemyError:
        report["warnings"].append(
            f"{EEX_NGP_SOURCE_NAME} failure run could not be recorded; no synthetic "
            "data was substituted."
        )


def _ingest_eex_source(
    session_factory,
    *,
    started: datetime,
    max_records: int,
    report: dict[str, Any],
) -> None:
    """Fetch, persist and audit one explicit EEX NGP capture in an isolated session.

    The EEX transaction is separate from the ECB/ENTSOG/GIE session, so an EEX
    refusal cannot roll back an independent provider's committed work. Mapping,
    revision and record-limit refusals still commit the raw archive retained by
    the persistence helper; only stable codes and counts reach the report.
    """

    source_name = EEX_NGP_SOURCE_NAME
    run_id = _new_run_id(source_name)
    detail: dict[str, Any] = {
        "records": 0,
        "received_records": 0,
        "skipped_records": 0,
        "archived_pages": None,
        "status": "failed",
    }
    report["sources"][source_name] = detail

    try:
        capture = fetch_eex_public_capture()
    except EexPublicDownloadError as error:
        code = _safe_eex_error_code(error, fallback="eex_ngp_fetch_failed")
        detail["code"] = code
        # Fetch fails before any raw bytes can be archived: zero is confirmed.
        detail["archived_pages"] = 0
        report["failures"].append({"source": source_name, "code": code})
        report["warnings"].append(
            f"{source_name} fetch failed explicitly ({code}); no synthetic data was "
            "substituted."
        )
        _record_eex_failure_run(
            session_factory,
            started=started,
            run_id=run_id,
            code=code,
            report=report,
        )
        return

    detail["raw_sha256"] = capture.raw_sha256
    detail["raw_byte_length"] = capture.raw_byte_length
    detail["source_receipt_at_utc"] = capture.retrieved_at_utc.isoformat()

    try:
        with session_factory() as session:
            try:
                outcome = persist_eex_ngp_capture(
                    session,
                    capture=capture,
                    gas_day_calendar_contract=_eex_ngp_calendar_contract(),
                    run_id=run_id,
                    max_records=max_records,
                )
            except (
                EexNgpIngestionError,
                EexNgpParseError,
                EexNgpPersistenceError,
                SQLAlchemyError,
            ) as error:
                code = _safe_eex_error_code(
                    error, fallback="eex_ngp_persistence_failed"
                )
                retained_archive_id = getattr(error, "retained_archive_id", None)
                retained_archived_pages = getattr(
                    error, "retained_archived_pages", None
                )
                detail["code"] = code
                # Retention is unconfirmed until this transaction commits. Never
                # turn an uncommitted archive, or a missing annotated identity,
                # into a claimed zero or one.
                detail["archived_pages"] = None
                detail.pop("archive_id", None)
                report["failures"].append({"source": source_name, "code": code})
                report["warnings"].append(
                    f"{source_name} refused canonical writes ({code}); existing rows "
                    "were kept and the retained raw archive is committed where valid."
                )
                try:
                    _record_run(
                        session,
                        source_name,
                        "failed",
                        started,
                        0,
                        f"eex:{code}",
                        run_id=run_id,
                    )
                    # This commit is what retains an archive created before a
                    # mapping/revision/limit refusal.
                    session.commit()
                except SQLAlchemyError:
                    session.rollback()
                    report["warnings"].append(
                        f"{source_name} failure run could not be recorded; no "
                        "synthetic data was substituted."
                    )
                    return
                if (
                    isinstance(retained_archive_id, str)
                    and retained_archive_id
                    and retained_archived_pages == 1
                ):
                    # The commit above retained the raw archive, so the helper's
                    # exact identity may now be reported as confirmed retention.
                    detail["archived_pages"] = retained_archived_pages
                    detail["archive_id"] = retained_archive_id
                return

            _record_run(
                session,
                source_name,
                "succeeded",
                started,
                outcome["records"],
                EEX_NGP_SOURCE_REFERENCE,
                run_id=run_id,
            )
            session.commit()
    except SQLAlchemyError:
        code = "eex_ngp_transaction_failed"
        detail["status"] = "failed"
        detail["code"] = code
        # A failed transaction cannot claim that any raw archive survived.
        detail["archived_pages"] = None
        detail.pop("archive_id", None)
        report["failures"].append({"source": source_name, "code": code})
        report["warnings"].append(
            f"{source_name} transaction failed ({code}); no synthetic data was "
            "substituted."
        )
        return

    detail.update(outcome)
    detail["status"] = "succeeded"


def _ingest_entsog_source(
    client,
    session,
    *,
    route: str,
    args,
    started: datetime,
    report: dict[str, Any],
    point_directions: tuple[str, ...] | None = None,
) -> None:
    """Execute one ENTSOG route while keeping other source transactions usable."""
    if route == "entsog-tariffs":
        _ingest_entsog_tariffs(client, session, args=args, started=started, report=report)
        return
    if point_directions is None:
        point_directions = getattr(args, "entsog_point_direction", ())
    point_directions = _validate_entsog_point_directions(point_directions)
    point_scope = ",".join(point_directions)
    source_name = {
        "entsog": "ENTSOG",
        "entsog-capacity": "ENTSOG-capacity",
        "entsog-reference": "ENTSOG-reference",
        "entsog-tariffs": "ENTSOG-tariffs",
    }[route]
    run_id = _new_run_id(source_name)
    results: list[EntsogFetchResult] = []
    persistence_started = False
    selected_window = None
    detail: dict[str, Any] = {
        "records": 0,
        "dataset": route,
        "complete": False,
        "snapshot_consistent": False,
    }
    report["sources"][source_name] = detail
    if route == "entsog-reference":
        refreshed_at = _recent_reference_refresh(
            session,
            getattr(args, "entsog_reference_max_age_hours", None),
            now=started,
            source_name=source_name,
        )
        if refreshed_at is not None:
            # Not a read at all: nothing fetched, nothing written, no run row. The report says
            # so, so a skipped refresh is never mistaken for a complete one.
            detail.update(
                {
                    "status": "skipped_fresh",
                    "complete": None,
                    "last_refreshed_at_utc": refreshed_at.isoformat(),
                }
            )
            return
    try:
        if route == "entsog-reference":
            queries = (
                ("connectionpoints", {"extended": "1"}),
                ("operatorpointdirections", {"hasData": "1"}),
            )
        else:
            policy = EntsogWindowPolicy(
                args.entsog_from, args.entsog_to,
                getattr(args, "entsog_lookback_gas_days", None),
            )
            selected_window = policy.select(getattr(args, "entsog_window_anchor", None))
            detail["window"] = selected_window.metadata()
            if point_scope:
                detail["point_direction"] = point_scope
                detail["point_directions"] = list(point_directions)
            window = {"from": selected_window.from_date, "to": selected_window.to_date}
            indicators = ("Physical Flow",) if route == "entsog" else ENTSOG_CAPACITY_INDICATORS
            queries = tuple(
                (
                    "operationaldatas",
                    {
                        **window,
                        "indicator": indicator,
                        **({"pointDirection": point_scope} if point_scope else {}),
                    },
                )
                for indicator in indicators
            )
        for dataset, filters in queries:
            results.append(
                fetch_entsog_dataset(
                    client,
                    dataset,
                    filters=filters,
                    max_records=args.limit,
                    page_size=min(
                        args.entsog_page_size,
                        ENTSOG_DATASET_MAX_PAGE_SIZE.get(dataset, args.entsog_page_size),
                    ),
                    max_pages=args.entsog_max_pages,
                )
            )
        detail.update(
            {
                "complete": all(result.complete for result in results),
                "queries": [
                    {
                        "reference": result.source_reference,
                        "received_at_utc": result.received_at_utc.isoformat(),
                        "received_records": result.record_count,
                        "complete": result.complete,
                        "stop_reason": result.stop_reason,
                    }
                    for result in results
                ],
                "pages_fetched": sum(len(result.pages) for result in results),
                "received_records": sum(result.record_count for result in results),
            }
        )
        persistence_started = True
        if route == "entsog-reference":
            counts = persist_entsog_reference(
                session,
                results=results,
                run_id=run_id,
                replace_network=_replace_reference_network,
            )
        else:
            counts = persist_entsog_observations(
                session,
                results=results,
                run_id=run_id,
                model=FlowObservationRecord if route == "entsog" else CapacityObservationRecord,
            )
        detail.update(counts)
        warnings = (
            not detail["complete"]
            or bool(counts.get("skipped_records"))
            or bool(counts.get("skipped_tables"))
            or bool(selected_window and selected_window.rolling)
        )
        status = "SUCCEEDED_WITH_WARNINGS" if warnings else "succeeded"
        detail["status"] = status
        _record_run(
            session,
            source_name,
            status,
            started,
            counts["records"],
            " | ".join(result.source_reference for result in results)
            + (f" | {selected_window.reference}" if selected_window else ""),
            run_id=run_id,
        )
        if warnings:
            if selected_window and selected_window.rolling:
                report["warnings"].append(
                    f"{source_name} includes gas day {selected_window.open_gas_day_label} open at "
                    "the run anchor; offset exhaustion does not establish closed-day coverage."
                )
            report["warnings"].append(
                f"{source_name} has a bounded partial result or skipped normalization; "
                "see per-query completeness and row counters. Snapshot consistency is unproven."
            )
    except (
        EntsogTransportError,
        EntsogIngestionError,
        EntsogObservationPersistenceError,
        ValueError,
        SQLAlchemyError,
    ) as exc:
        # Every canonical operation owns a savepoint. Expected source failures
        # retain raw evidence and cannot roll back independent ECB/GIE work.
        code = getattr(exc, "code", "entsog_normalization_or_persistence_failed")
        prefix = getattr(exc, "validated_prefix_result", None)
        if prefix is not None and not persistence_started:
            results.append(prefix)
        if results and not persistence_started:
            # A later query may fail after earlier queries returned valid pages.
            # Retain those completed queries without normalizing a partial batch.
            try:
                archived = archive_entsog_pages(session, results)
                detail["archived_pages"] = sum(map(len, archived))
                detail["received_records"] = sum(result.record_count for result in results)
                detail["pages_fetched"] = sum(len(result.pages) for result in results)
                detail["queries"] = [
                    {
                        "reference": result.source_reference,
                        "complete": result.complete,
                        "stop_reason": result.stop_reason,
                    }
                    for result in results
                ]
            except EntsogIngestionError as archive_error:
                code = archive_error.code
        detail["status"] = "failed"
        _record_run(session, source_name, "failed", started, 0, f"entsog:{code}", run_id=run_id)
        report["failures"].append({"source": source_name, "code": code})
        report["warnings"].append(
            f"{source_name} refused canonical writes ({code}); existing rows kept."
        )


#: The polite floor between two ENTSOG tariff queries (seconds).
ENTSOG_TARIFF_MIN_PACE_SECONDS = 2.0


def entsog_tariff_window(started: datetime) -> dict[str, str]:
    """The current gas year and the next, as an ENTSOG query window."""

    year = started.year if started.month >= 10 else started.year - 1
    return {"from": f"{year}-10-01", "to": f"{year + 2}-09-30"}


def _recent_tariff_points(
    session, *, window: dict[str, str], max_age_hours, now: datetime
) -> set[str]:
    """Points whose tariff read for ``window`` is archived complete within ``max_age_hours``.

    The raw archive is the resume marker: a point is read, archived and normalised in one
    committed step, so a run stopped part-way (a refusal, a restart, the scheduler's retry)
    resumes at the first point it had not finished.
    """

    from eurogas_nexus.db.models import RawPayloadArchiveRecord

    if max_age_hours is None:
        return set()
    if not 0 < float(max_age_hours) <= 24 * 7:
        raise ValueError("the ENTSOG-tariffs max age must be within (0, 168] hours.")
    cutoff = now - timedelta(hours=float(max_age_hours))
    from eurogas_nexus.db.repositories.raw_archive import load_raw_payload_json

    done: set[str] = set()
    for receipt in session.query(RawPayloadArchiveRecord).filter(
        RawPayloadArchiveRecord.source_system == "ENTSOG",
        RawPayloadArchiveRecord.dataset == "tariffsfulls",
        RawPayloadArchiveRecord.received_at_utc >= cutoff,
    ):
        # Each page is kept once under its digest; the receipt no longer carries it.
        payload = load_raw_payload_json(session, receipt)
        meta = (payload or {}).get("meta") or {}
        query = meta.get("query") or {}
        if query.get("from") != window["from"] or query.get("to") != window["to"]:
            continue
        total, limit = meta.get("total"), meta.get("limit")
        complete = total == 0 or (
            isinstance(total, int) and isinstance(limit, int) and 0 <= limit and total <= limit
        )
        if complete and query.get("pointKey"):
            done.add(str(query["pointKey"]))
    return done


def _ingest_entsog_tariffs(client, session, *, args, started: datetime, report) -> None:
    """Read ENTSOG tariffs point by point: paced, each point committed, resumable.

    Scope: every point of ``entsog_tariffs.read_points`` (or ``--entsog-tariff-point``), for
    the current and the next gas year. One query per point, at least
    ``ENTSOG_TARIFF_MIN_PACE_SECONDS`` apart; each point's pages are archived and its rows
    upserted and committed before the next point is read, so a stopped run keeps what it read.
    With ``--entsog-tariffs-max-age-hours`` a point read within that age is skipped, which is
    how a scheduled retry resumes. Revisions follow the register's rule: a re-read upserts by
    tariff id, the receipt instant and download date say which publication is held.
    """

    source_name = "ENTSOG-tariffs"
    run_id = _new_run_id(source_name)
    # Earlier routes of this run are durable before points are committed or rolled back one
    # by one.
    session.commit()
    bundle = load_bundle()
    points = list(getattr(args, "entsog_tariff_point", None) or read_points(bundle))
    window = entsog_tariff_window(started)
    pace = max(
        ENTSOG_TARIFF_MIN_PACE_SECONDS,
        float(getattr(args, "entsog_pace_seconds", None) or ENTSOG_TARIFF_MIN_PACE_SECONDS),
    )
    detail: dict[str, Any] = {
        "records": 0,
        "dataset": "entsog-tariffs",
        "window": window,
        "points_planned": len(points),
        "points_read": 0,
        "points_resumed": 0,
        "points_incomplete": [],
        "points_failed": [],
        "pace_seconds": pace,
        "skipped_by_reason": {},
        "complete": False,
        # TAR-1: new tariff versions recorded and ``tariff.changed`` events published.
        "tariff_versions": 0,
        "tariff_events": 0,
    }
    report["sources"][source_name] = detail
    try:
        done = _recent_tariff_points(
            session,
            window=window,
            max_age_hours=getattr(args, "entsog_tariffs_max_age_hours", None),
            now=started,
        )
    except ValueError as exc:
        detail["status"] = "failed"
        report["failures"].append({"source": source_name, "code": "entsog_tariffs_max_age"})
        report["warnings"].append(str(exc))
        return
    reasons: dict[str, int] = {}
    first = True
    stop_code = None
    for point in points:
        if point in done:
            detail["points_resumed"] += 1
            continue
        if not first:
            time.sleep(pace)
        first = False
        try:
            result = fetch_entsog_dataset(
                client,
                "tariffsfulls",
                filters={"pointKey": point, **window},
                max_records=args.limit,
                page_size=min(
                    args.entsog_page_size,
                    ENTSOG_DATASET_MAX_PAGE_SIZE.get("tariffsfulls", args.entsog_page_size),
                ),
                max_pages=args.entsog_max_pages,
            )
            counts = persist_entsog_tariffs(
                session, results=[result], run_id=run_id, bundle=bundle, points=[point]
            )
            session.commit()
        except (EntsogTransportError, EntsogIngestionError, SQLAlchemyError) as exc:
            session.rollback()
            code = getattr(exc, "code", "entsog_tariffs_point_failed")
            detail["points_failed"].append({"point": point, "code": code})
            if getattr(exc, "status_code", None) == 429:
                stop_code = "entsog_rate_limited"
                break
            continue
        detail["points_read"] += 1
        detail["records"] += counts["records"]
        detail["tariff_versions"] += sum(counts.get("tariff_versions", {}).values())
        detail["tariff_events"] += counts.get("tariff_events", 0)
        if not result.complete:
            detail["points_incomplete"].append(point)
        for key, value in counts["skipped_by_reason"].items():
            reasons[key] = reasons.get(key, 0) + value
    detail["skipped_by_reason"] = reasons
    detail["complete"] = not detail["points_failed"] and not detail["points_incomplete"]
    if stop_code:
        detail["stop"] = stop_code
    status = (
        "failed"
        if detail["points_failed"] and not detail["points_read"] and not detail["points_resumed"]
        else ("succeeded" if detail["complete"] else "SUCCEEDED_WITH_WARNINGS")
    )
    detail["status"] = status
    _record_run(
        session,
        source_name,
        status,
        started,
        detail["records"],
        f"entsog-tariffsfulls;window={window['from']}..{window['to']};"
        f"points={detail['points_read']}/{len(points)};resumed={detail['points_resumed']};"
        f"failed={len(detail['points_failed'])}",
        run_id=run_id,
    )
    if status != "succeeded":
        report["warnings"].append(
            f"{source_name}: {len(detail['points_failed'])} point(s) failed, "
            f"{len(detail['points_incomplete'])} incomplete; the next run resumes them."
        )
    if status == "failed":
        report["failures"].append({"source": source_name, "code": stop_code or "entsog_tariffs"})


#: Run statuses that mean the ENTSOG reference network was brought to a complete read.
_REFERENCE_REFRESHED_STATUSES = ("succeeded", "SUCCEEDED_WITH_WARNINGS")


def _recent_reference_refresh(
    session, max_age_hours, *, now: datetime, source_name: str = "ENTSOG-reference"
) -> datetime | None:
    """When the ENTSOG reference was last refreshed, if within ``max_age_hours`` of ``now``.

    Only a run recorded as succeeded counts, and the reference route records success only
    after both reference queries were exhausted, so a partial read never defers the next one.
    """

    if max_age_hours is None:
        return None
    if not 0 < float(max_age_hours) <= 24 * 7:
        raise ValueError(f"the {source_name} max age must be within (0, 168] hours.")
    latest = (
        session.query(IngestionRunRecord.finished_at_utc)
        .filter(
            IngestionRunRecord.source_name == source_name,
            IngestionRunRecord.status.in_(_REFERENCE_REFRESHED_STATUSES),
            IngestionRunRecord.finished_at_utc.is_not(None),
        )
        .order_by(IngestionRunRecord.finished_at_utc.desc())
        .limit(1)
        .scalar()
    )
    if latest is None:
        return None
    if latest.tzinfo is None:
        latest = latest.replace(tzinfo=UTC)
    return latest if now - latest < timedelta(hours=float(max_age_hours)) else None


#: Countries for which GIE publishes no series of a product, checked live on 2026-11-13. GB has
#: published nothing since Brexit ("United Kingdom (Pre-Brexit)", status N, every field "-";
#: GB storage and LNG come from National Gas). LU has no storage (AGSI answers with an
#: LNG-shaped placeholder, ``gie_product_mismatch``) and no LNG terminal; DK has storage but
#: no LNG terminal (ALSI answers with status N placeholders). Such a combination is never
#: requested: it can only fail or store rows with no value.
GIE_UNPUBLISHED_COUNTRIES = {
    "AGSI": frozenset({"GB", "LU"}),
    "ALSI": frozenset({"GB", "DK", "LU"}),
}

#: The value columns of each GIE product. A normalized row with none of them is the provider's
#: placeholder for a country/day it has no data for (status N), not an observation.
GIE_VALUE_FIELDS = {
    "AGSI": (
        "inventory_twh",
        "working_capacity_twh",
        "fill_pct",
        "injection_twh_d",
        "withdrawal_twh_d",
    ),
    "ALSI": ("inventory_twh", "send_out_twh_d", "dtmi_twh"),
}


def _gie_countries(countries) -> list[str]:
    codes: list[str] = []
    for item in countries or ():
        if str(item).strip().lower() == "nwe":
            from eurogas_nexus.domain.fundamentals.balance import NWE_COUNTRIES

            codes += list(NWE_COUNTRIES)
        else:
            codes.append(str(item).strip().upper())
    return list(dict.fromkeys(codes))


def _gie_plan(
    countries,
    *,
    window: tuple[date, date] | None = None,
    skip_total: bool = False,
) -> list[tuple[str, GieProduct, str]]:
    """The GIE reads of one run: the Europe total, then each requested country.

    The fundamentals read storage and LNG by country, so a deployment that ingests only
    the Europe total leaves the north-west Europe balance empty. ``--gie-country nwe``
    adds the balance's own countries. A country/product combination GIE does not publish
    (``GIE_UNPUBLISHED_COUNTRIES``) is left out, whether named or implied by ``nwe``.
    """

    plan = [] if skip_total else [
        ("gie-agsi", GIE_AGSI_PRODUCT, "GIE-AGSI"),
        ("gie-alsi", GIE_ALSI_PRODUCT, "GIE-ALSI"),
    ]
    for code in _gie_countries(countries):
        if code not in GIE_UNPUBLISHED_COUNTRIES["AGSI"]:
            plan.append(("gie-agsi", GIE_AGSI_PRODUCT.for_country(code), f"GIE-AGSI-{code}"))
        if code not in GIE_UNPUBLISHED_COUNTRIES["ALSI"]:
            plan.append(("gie-alsi", GIE_ALSI_PRODUCT.for_country(code), f"GIE-ALSI-{code}"))
    if window is not None:
        # A history window: the provider's from/to filter on every read of the run.
        plan = [(route, product.for_window(*window), name) for route, product, name in plan]
    return plan


def _gie_unpublished(countries) -> list[str]:
    """The requested country/product combinations left out because GIE does not publish them."""

    return [
        f"GIE-{product}-{code}"
        for code in _gie_countries(countries)
        for product in ("AGSI", "ALSI")
        if code in GIE_UNPUBLISHED_COUNTRIES[product]
    ]


def _normalize_gie_page(
    product: GieProduct,
    page,
    *,
    fetch_reference: str = "",
) -> list[dict[str, Any]]:
    """Normalize one provider page and attach its per-page receipt metadata.

    The response-receipt instant is passed to the normalizer so a bare provider
    ``updatedAt`` (whose zone is not proven) uses the receipt while recording that
    substitution in ``metadata_json``. The exact archived raw-payload identity is
    stamped afterwards by :func:`_persist_gie_product`, which owns the archive
    call, so a row can never claim an archive that was not written.
    """

    if product.product == "AGSI":
        rows = gie_storage_observations_from_json(
            page.raw_payload, observed_at_utc=page.received_at_utc
        )
    else:
        rows = gie_lng_observations_from_json(
            page.raw_payload, observed_at_utc=page.received_at_utc
        )
    for row in rows:
        # The provider updatedAt must never replace the observed_at_utc the
        # persistence comparison keys on: it is carried as availability metadata.
        provider_updated_at = (row.get("metadata_json") or {}).get("updatedAt")
        metadata = dict(row.get("metadata_json") or {})
        metadata.update(
            {
                "source_page": page.page,
                "source_page_size": page.size,
                "provider_last_page": page.last_page,
                "provider_total_on_page": page.total_on_page,
                "source_receipt_at_utc": page.received_at_utc.isoformat(),
                "fetch_reference": fetch_reference,
            }
        )
        if provider_updated_at is not None:
            metadata["provider_updated_at"] = provider_updated_at
        row["metadata_json"] = metadata
    return rows


def _persist_gie_product(
    session,
    *,
    product: GieProduct,
    source_name: str,
    gie_result,
    model,
    started: datetime,
) -> dict[str, Any]:
    """Persist one product's bounded batch with revision-safe, exact lineage.

    The whole product batch is archived, normalized and written inside one
    SAVEPOINT of the caller's transaction:

    * every page is archived first and its **exact** ``archive_id`` + payload
      SHA-256 is stamped on the rows normalized from that page;
    * a page whose payload could not be archived (size/policy) fails the product
      closed -- canonical rows are never written claiming archive lineage that
      does not exist;
    * a semantically unchanged existing row is left byte-for-byte unchanged; a
      revised measurement (a quantity or the name, received later) replaces the
      current row and writes the replaced version to ``observation_revisions`` in
      the same savepoint;
    * a change to the row's identity (source, dataset, facility, country,
      period), or a change not received after the stored version, is refused
      (``gie_revision_identity_conflict`` / ``gie_revision_not_newer``) and the
      savepoint rollback leaves every original row untouched, with no partial
      canonical write surviving the failure.

    Returns a report fragment with counts and, on failure, an explicit failure
    entry carrying only counts and observation ids -- never provider payload.
    """

    run_id = _new_run_id(source_name)
    archive_refs: list[dict[str, str]] = []
    partial_archive = _archive_page_payloads(
        session,
        product=product,
        source_name=source_name,
        gie_result=gie_result,
        archive_refs=archive_refs,
    )
    if partial_archive is not None:
        return _gie_persist_failure(
            session,
            source_name=source_name,
            started=started,
            run_id=run_id,
            code=partial_archive.code,
            observation_ids=[],
            archived_pages=len(archive_refs),
            warning=(
                f"{source_name} did not persist canonical rows: {partial_archive}. No row "
                "was written that claimed archive lineage it does not have."
            ),
        )

    # Normalize each page and stamp exactly that page's archive identity on its
    # rows; the per-page archive count and normalized row count must agree.
    rows: list[dict[str, Any]] = []
    for page, archive_ref in zip(gie_result.pages, archive_refs, strict=True):
        page_rows = _normalize_gie_page(
            product, page, fetch_reference=gie_result.source_reference
        )
        for row in page_rows:
            metadata = dict(row.get("metadata_json") or {})
            metadata.update(archive_ref)
            row["metadata_json"] = metadata
        rows.extend(page_rows)

    # Validate before any canonical side effect, so a synthetic / empty provider
    # payload fails the product without touching the observation tables.
    _reject_synthetic_gie_rows(rows, product=product.product)
    # The provider's placeholder for a day it has no data for (status N, every value "-")
    # is not an observation: storing it reads as a blank day. The page stays archived.
    value_fields = GIE_VALUE_FIELDS[product.product]
    received = len(rows)
    rows = [row for row in rows if any(row.get(field) is not None for field in value_fields)]
    valueless = received - len(rows)
    if received and not rows:
        _record_run(
            session, source_name, "failed", started, 0, "no_published_values", run_id=run_id
        )
        return {
            "failure": {"source": source_name, "code": "gie_no_published_values", "records": 0},
            "warning": (
                f"{source_name} returned {received} rows and none carries a value; GIE "
                "publishes nothing for this series. Nothing was stored."
            ),
            "counts": {"records": 0, "inserted": 0, "unchanged": 0, "skipped_records": valueless},
        }
    if not rows:
        _record_run(session, source_name, "failed", started, 0, "empty_response", run_id=run_id)
        return {
            "failure": {"source": source_name, "code": "gie_empty_response", "records": 0},
            "warning": f"{source_name} returned no observations.",
            "counts": {"records": 0, "inserted": 0, "unchanged": 0},
        }
    observation_ids = _observation_ids(rows)

    try:
        with session.begin_nested():
            stamped_rows = _stamp_lineage(
                rows, run_id=run_id, adapter_version="public-source-ingestor/1"
            )
            outcome = upsert_revision_safe_observation_rows(
                session,
                model,
                stamped_rows,
                revisions=RevisionPolicy(
                    GIE_REVISABLE_FIELDS[
                        "storage_observations" if product.product == "AGSI" else "lng_observations"
                    ]
                ),
            )
            session.flush()
    except GieRevisionRequiresHistoryError as exc:
        return _gie_persist_failure(
            session,
            source_name=source_name,
            started=started,
            run_id=run_id,
            code=exc.code,
            observation_ids=observation_ids,
            archived_pages=len(archive_refs),
            warning=(
                f"{source_name} refused a changed row ({exc.code}); the original rows "
                "are unchanged and no partial canonical write was kept. Only a later "
                "value under the same source and natural key is stored as a revision."
            ),
        )

    _record_run(
        session,
        source_name,
        "succeeded" if gie_result.complete else "SUCCEEDED_WITH_WARNINGS",
        started,
        len(rows),
        gie_result.source_reference,
        run_id=run_id,
    )
    return {
        "failure": None,
        "warning": None,
        "counts": {
            "records": len(rows),
            "inserted": outcome["inserted"],
            "updated": outcome["updated"],
            "unchanged": outcome["unchanged"],
            "revised": outcome["revised"],
            "skipped_records": valueless,
            "archived_pages": len(archive_refs),
        },
    }


class _GieArchiveLineageError(RuntimeError):
    """A GIE payload could not be archived, so canonical rows must not be written."""

    code = "gie_archive_lineage_required"


def _archive_page_payloads(
    session,
    *,
    product: GieProduct,
    source_name: str,
    gie_result,
    archive_refs: list[dict[str, str]],
) -> _GieArchiveLineageError | None:
    """Archive every page and append its exact reference to ``archive_refs``.

    Returns ``None`` on success. Any page that cannot be archived (size/policy)
    stops the product: an :class:`_GieArchiveLineageError` is returned so the
    caller fails closed instead of writing canonical rows that claim archive
    lineage which does not exist.
    """

    for page in gie_result.pages:
        archive_ref = _archive_raw_payload(
            session,
            source_system="GIE",
            dataset=product.product,
            source_reference=page.source_reference,
            payload_json=page.raw_payload,
            record_count=len(page.records),
            received_at=page.received_at_utc,
        )
        if archive_ref is None:
            return _GieArchiveLineageError(
                "GIE raw payload could not be archived for "
                f"{source_name} page {page.page}; refusing to persist canonical "
                "rows without exact archive lineage."
            )
        archive_refs.append(archive_ref)
    return None


def _gie_persist_failure(
    session,
    *,
    source_name: str,
    started: datetime,
    run_id: str,
    code: str,
    observation_ids: list[str],
    archived_pages: int,
    warning: str,
) -> dict[str, Any]:
    """Record the real failed run and return counts/ids only -- never payload."""

    _record_run(
        session,
        source_name,
        "failed",
        started,
        0,
        f"persist:{code}",
        run_id=run_id,
    )
    return {
        "failure": {
            "source": source_name,
            "code": code,
            "observation_ids": observation_ids,
            "records": 0,
        },
        "warning": warning,
        "counts": {
            "records": 0,
            "inserted": 0,
            "unchanged": 0,
            "refused": len(observation_ids),
            "archived_pages": archived_pages,
        },
    }


def _observation_ids(rows: list[dict[str, Any]]) -> list[str]:
    """Return distinct observation ids without ever quoting provider payload."""

    seen: list[str] = []
    for row in rows:
        observation_id = str(row.get("observation_id") or "")
        if observation_id and observation_id not in seen:
            seen.append(observation_id)
    return seen


def _reject_synthetic_gie_rows(
    rows: list[dict[str, Any]], *, product: str
) -> None:
    """Refuse to persist anything that is not a real GIE provider row.

    Bounded guard for the new GIE path: a mock/simulated row or a row attributed to
    another source system fails the run instead of being written as if it were live
    provider data.
    """

    for row in rows:
        if row.get("source_system") != "GIE":
            raise RuntimeError(
                f"GIE {product} produced a row attributed to "
                f"{row.get('source_system')!r}; refusing to persist synthetic data."
            )
        observation_id = str(row.get("observation_id") or "")
        if observation_id.startswith(("mock-", "sim-")):
            raise RuntimeError(
                f"GIE {product} produced a synthetic observation id "
                f"{observation_id!r}; refusing to persist it."
            )
        metadata = row.get("metadata_json") or {}
        if metadata.get("simulated") or metadata.get("mock"):
            raise RuntimeError(
                f"GIE {product} produced a row marked simulated/mock; refusing it."
            )




def _stamp_lineage(
    rows: list[dict[str, Any]],
    *,
    run_id: str,
    adapter_version: str,
) -> list[dict[str, Any]]:
    """Attach CR-09 lineage metadata to normalized rows before persistence."""

    stamped: list[dict[str, Any]] = []
    for row in rows:
        metadata = dict(row.get("metadata_json") or {})
        metadata["ingestion_run_id"] = run_id
        metadata["adapter_version"] = adapter_version
        stamped.append({**row, "metadata_json": metadata})
    return stamped


def _new_run_id(source_name: str) -> str:
    return f"run-{source_name.lower()}-{uuid.uuid4().hex[:12]}"

def _record_run(
    session,
    source_name: str,
    status: str,
    started: datetime,
    records: int,
    reference: str,
    *,
    run_id: str | None = None,
) -> None:
    """Write one run row and audit event with only explicitly declared aliases.

    ``source_id`` is the partition key the public source read model uses for its
    latest-run view. Assigning it from an exact, declared table keeps each CLI
    run attached to its registered source, while an unknown name preserves the
    historical blank value rather than deriving an id from the name. The dataset
    is likewise blank unless this CLI has a declared dataset for that run.
    """

    source_id = RUN_SOURCE_ID_BY_SOURCE_NAME.get(source_name, "")
    dataset = RUN_DATASET_BY_SOURCE_NAME.get(source_name, "")
    finished_at = datetime.now(UTC)
    session.merge(
        IngestionRunRecord(
            run_id=run_id or f"run-{source_name.lower()}-{uuid.uuid4().hex[:12]}",
            source_name=source_name,
            source_id=source_id,
            dataset=dataset,
            status=status,
            started_at_utc=started,
            finished_at_utc=finished_at,
            notes=f"{records} normalized records upserted from {reference}.",
            # A gate refusal carries its stable reason (``source_not_approved`` ...), so the
            # Source Center and Data feeds show why nothing was read, never a silent gap.
            error_code=reference.removeprefix("gate:")[:96]
            if status == "failed" and reference.startswith("gate:")
            else None,
        )
    )
    record_audit_event(
        session,
        event_type="ingestion",
        principal="operator",
        action="public_source_ingest",
        resource=f"source:{source_name}",
        outcome=status,
        severity="warning" if status == "failed" else "info",
        detail=f"{records} normalized records from {reference}.",
        source_system="eurogas-nexus",
        now_utc=finished_at,
    )


def _replace_reference_network(
    session,
    *,
    nodes: list[dict[str, Any]],
    facilities: list[dict[str, Any]],
    hubs: list[dict[str, Any]],
    tso_access_points: list[dict[str, Any]],
) -> dict[str, Any]:
    """Bring the ENTSOG reference snapshot to a complete read, table by table.

    Each table is updated only when its incoming payload is non-empty, so a
    partial provider response can never wipe the existing reference network.
    Rows are upserted in place under their stable ids; a point the provider no
    longer publishes is retired (kept and marked), never deleted, because flows,
    mappings and access points reference it. A repeat run is therefore safe on
    PostgreSQL (deleting ``reference_nodes`` violated
    ``reference_tso_access_points_point_id_fkey`` on the second live run).
    Operator-maintained tables (edges, node/facility mappings, topology/market
    mappings) and non-ENTSOG rows are never touched. The whole step runs inside
    the caller's transaction, so any failure (including a foreign-key conflict
    on an operator edge that references a removed node) rolls everything back.
    """

    if not any((nodes, facilities, hubs, tso_access_points)):
        raise RuntimeError(
            "ENTSOG returned no reference-network rows; existing topology was kept."
        )

    node_ids = {row["id"] for row in nodes}
    now = datetime.now(UTC)
    # Hub codes are unique and their derivation depends on the set of points read, so the
    # read reconciles them by identity with what the store holds (for example a network
    # seeded from the shipped bundle): an id keeps its code, a held code is never taken.
    hubs = reconcile_hub_codes(
        hubs, dict(session.query(ReferenceMarketHub.hub_code, ReferenceMarketHub.id).all())
    )
    summary: dict[str, Any] = {"replaced": 0, "retired": 0, "skipped_tables": []}
    for model, rows in (
        (ReferenceNode, nodes),
        (ReferenceFacility, facilities),
        (ReferenceMarketHub, hubs),
        (ReferenceTsoAccessPoint, tso_access_points),
    ):
        if not rows:
            summary["skipped_tables"].append(model.__tablename__)
            continue
        prepared: list[dict[str, Any]] = []
        for row in rows:
            prepared_row = {**row, "created_at_utc": now}
            if model is ReferenceTsoAccessPoint and prepared_row["point_id"] not in node_ids:
                prepared_row["point_id"] = None
            prepared.append(prepared_row)
        outcome = upsert_reference_snapshot(
            session,
            model,
            prepared,
            source_system="ENTSOG",
            retired_at_utc=now,
        )
        summary["replaced"] += outcome["upserted"]
        summary["retired"] += outcome["retired"]
    session.flush()
    # ONT-02: the provider's point and operator keys become source_entity_mappings, so every
    # ENTSOG identifier resolves through one table; a key ENTSOG has never published stays
    # unresolved and is listed on the Sources page.
    from eurogas_nexus.application.identity_resolution import (
        entsog_reference_identities,
        record_identities,
    )

    summary["identity_mappings"] = record_identities(
        session, entsog_reference_identities(nodes, tso_access_points)
    )
    return summary


def _identity_summary(session_factory) -> dict[str, Any]:
    from eurogas_nexus.application.identity_resolution import identity_report

    try:
        with session_factory() as session:
            report = identity_report(session)
    except SQLAlchemyError as exc:
        return {"error": exc.__class__.__name__}
    return {
        source_id: {
            "checked": entry["checked"],
            "resolved": entry["resolved"],
            "rows_unresolved": entry["rows_unresolved"],
            "unresolved": entry["unresolved"][:50],
        }
        for source_id, entry in report.items()
        if source_id in {"src-entsog", "src-gie"}
    }


def _emit(payload: dict[str, Any], *, as_json: bool) -> int:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    elif payload.get("ok"):
        counts = ", ".join(
            f"{source}={detail['records']}" for source, detail in payload.get("sources", {}).items()
        )
        print(f"public source ingestion succeeded: {counts}")
    else:
        failures = payload.get("failures") or []
        if failures:
            detail = ", ".join(
                f"{failure.get('source')}:{failure.get('code')}" for failure in failures
            )
        else:
            detail = str(payload.get("error"))
        print(f"public source ingestion failed: {detail}")
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
