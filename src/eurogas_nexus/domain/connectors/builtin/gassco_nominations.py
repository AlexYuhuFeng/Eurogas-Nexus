"""Gassco exit nominations connector manifest (src-gassco-nominations).

The day's aggregated nominations per exit point of the Norwegian shelf, as Gassco publishes
them beside its market messages: one script (``scripts/ops/ingest_gassco_nominations.py``),
its own table (``gassco_exit_nominations``, kept apart from the measured ENTSOG flows) and
its own rhythm. No key. Reuse is recorded in ``domain/observations/remit_platforms``
(confirmed by the desk with Gassco).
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
    source_id="src-gassco-nominations",
    system="GASSCO",
    attribution="Source: Gassco",
    category="infrastructure",
    datasets=("norwegian-exit-nominations",),
    description="Gassco aggregated exit nominations: the volume nominated for the current "
    "gas day at each exit point of the Norwegian shelf (Dornum, Emden, Zeebrugge, Dunkerque, "
    "Easington, St Fergus, Nybro and others) and Gassco's own total, in MSm3, read from "
    "Gassco's web feed (scripts/ops/ingest_gassco_nominations.py). A figure is stored when "
    "it changes. Free, no key; reuse confirmed by the desk with Gassco.",
    entitled=False,
    # Gassco republishes the figures through the day (hourly when read on 2026-12-10); a
    # changed figure is held within a quarter of an hour of its publication.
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
        "adapter_version": "gassco-nominations-web-feed-v1",
    },
    # The stored dataset and how old its newest period may be (FRESH-01).
    dataset_freshness=(
        DatasetFreshness(
            "Exit nominations (Gassco)",
            36,
            72,
            "Daily: a figure per exit point for each gas day, revised through the day.",
        ),
    ),
)
