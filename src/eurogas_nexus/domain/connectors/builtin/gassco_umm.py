"""Gassco UMM connector manifest (src-gassco-umm).

Norwegian production, processing and export pipeline messages, which neither GIE's platform
nor ENTSOG carries. Its own connector, like ``src-entsog-umm``: one script
(``scripts/ops/ingest_remit_web_feed.py``), the shared table (``remit_umm_messages``) and
its own rhythm. Read from the platform's web feed in ACER's format; no key. Reuse is
recorded in ``domain/observations/remit_platforms`` (confirmed by the desk with Gassco).
"""

from __future__ import annotations

from eurogas_nexus.domain.connectors.manifest import ConnectorManifest
from eurogas_nexus.domain.dataops.contracts import (
    AccessMode,
    DatasetFreshness,
    FreshnessPolicy,
    RateLimitPolicy,
    RetryPolicy,
    ScheduleType,
    SourceCalendar,
    SourceClass,
    SourceScheduleSpec,
)

MANIFEST = ConnectorManifest(
    source_id="src-gassco-umm",
    system="GASSCO_UMM",
    attribution="Source: Gassco",
    category="infrastructure",
    datasets=("norwegian-umm-outages",),
    description="Gassco urgent market messages: planned and unplanned unavailability of "
    "Norwegian fields, processing plants and export pipelines, read from Gassco's web feed "
    "in ACER's format (scripts/ops/ingest_remit_web_feed.py) and stored with the REMIT "
    "outages. Free, no key; reuse confirmed by the desk with Gassco.",
    entitled=False,
    # The feed lists recent publications only, so it is read often; a run that finds no
    # entry is a normal run.
    freshness_minutes=15,
    integration="api",
    operations={
        "source_class": SourceClass.PUBLIC,
        "access_mode": AccessMode.PUBLIC_HTTP,
        "schedulable": True,
        "enabled_default": True,
        "schedule": SourceScheduleSpec(
            schedule_type=ScheduleType.INTERVAL,
            interval_seconds=15 * 60,
        ),
        "calendar": SourceCalendar.GAS_MARKET,
        "freshness_policy": FreshnessPolicy(15, 60, 240),
        "retry_policy": RetryPolicy(3, 60.0, 900.0),
        "rate_limit_policy": RateLimitPolicy(6, 3600.0, 10.0, 1),
        "adapter_version": "gassco-umm-web-feed-v1",
    },
    # The stored datasets and how old each one's newest period may be (FRESH-01).
    dataset_freshness=(
        DatasetFreshness(
            "Outages (Gassco UMM)",
            720,
            2160,
            "Event-driven: a message when a Norwegian outage is planned, changes or ends; "
            "weeks without one happen.",
        ),
    ),
)
