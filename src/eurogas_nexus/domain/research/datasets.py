"""DatasetSpec, immutable DatasetSnapshot metadata, and point-in-time builder.

The builder owns forecast-origin alignment, bounded feature computation,
target labelling, leakage validation, quality reporting, and content hashing.
It does not own model training.
"""

from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from eurogas_nexus.domain.research.feature_transforms import (
    apply_transform,
    cutoff_offsets,
    is_declarative,
    validate_declarative_feature,
)
from eurogas_nexus.domain.research.features import FeatureDefinition
from eurogas_nexus.domain.research.leakage import LeakageValidator
from eurogas_nexus.domain.research.resampling import (
    ResampledValue,
    ResamplingPolicy,
    bounded_resample,
)
from eurogas_nexus.domain.research.targets import TargetDefinition
from eurogas_nexus.domain.research.temporal import (
    DatasetMode,
    DatasetPointInTimePolicy,
    ObservationKind,
    TemporalIntegrityState,
    as_of_eligible,
    forecast_vintage_at,
)


def _json_safe(value: Any) -> Any:
    """Make metadata JSON-serializable without losing temporal semantics."""

    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


class DatasetSplitType(StrEnum):
    TIME_SPLIT = "TIME_SPLIT"


# These are service-safety ceilings, not training-policy limits. The origin
# ceiling bounds request work while retaining multi-year hourly histories;
# the lookback ceiling prevents an accidental unbounded historical query. They
# do not cap the number of rows returned by the observation query.
MAX_DATASET_ORIGINS = 250_000
MAX_DATASET_HISTORY_LOOKBACK = timedelta(days=3650)
MAX_ORIGIN_FREQUENCY_DIGITS = 11
MAX_ORIGIN_FREQUENCY_HOURS = 23_999_999_999
MAX_ORIGIN_FREQUENCY_DAYS = 999_999_999


class DatasetSplit(BaseModel):
    """One time-based split specification."""

    name: str
    split_type: DatasetSplitType = DatasetSplitType.TIME_SPLIT
    start: datetime
    end: datetime
    embargo_before: timedelta = Field(default=timedelta(0))
    gap_after: timedelta = Field(default=timedelta(0))

    def contains(self, value: datetime) -> bool:
        value_utc = _utc(value)
        return _utc(self.start) <= value_utc < _utc(self.end)


def walk_forward_folds(
    start: datetime,
    end: datetime,
    *,
    train: timedelta,
    test: timedelta,
    step: timedelta | None = None,
    embargo: timedelta = timedelta(0),
    expanding: bool = True,
) -> list[list[DatasetSplit]]:
    """Walk-forward (rolling-origin) folds: train on the past, test on the next block.

    Each fold is a non-overlapping ``[train, test]`` pair ready to be a spec's
    ``split_specs``. ``embargo`` is left empty between the end of training and the start of
    testing, so a label whose horizon reaches into the test block is never trained on.
    ``expanding`` keeps the training start at ``start``; otherwise the window rolls with
    fixed length ``train``. A fold whose test block would pass ``end`` is not produced.
    """

    if train <= timedelta(0) or test <= timedelta(0) or embargo < timedelta(0):
        raise ValueError("train and test must be positive and embargo non-negative")
    step = step or test
    if step <= timedelta(0):
        raise ValueError("step must be positive")
    start, end = _utc(start), _utc(end)
    folds: list[list[DatasetSplit]] = []
    test_start = start + train + embargo
    index = 0
    while test_start + test <= end:
        train_end = test_start - embargo
        train_start = start if expanding else train_end - train
        folds.append(
            [
                DatasetSplit(name=f"fold{index}-train", start=train_start, end=train_end),
                DatasetSplit(
                    name=f"fold{index}-test",
                    start=test_start,
                    end=test_start + test,
                    embargo_before=embargo,
                ),
            ]
        )
        index += 1
        test_start += step
    return folds


class DatasetSpec(BaseModel):
    """Declarative, versioned dataset definition."""

    # An unknown key used to be dropped in silence: a spec with ``"frequency": "1d"``
    # instead of ``forecast_origin_frequency`` built an hourly dataset with no warning.
    model_config = ConfigDict(extra="forbid")

    dataset_spec_id: str
    name: str
    description: str
    version: str = "dataset-spec/v1"
    target_ids: list[str]
    feature_ids: list[str] = Field(default_factory=list)
    entity_ids: list[str] = Field(default_factory=list)
    start: datetime
    end: datetime
    history_lookback: timedelta = Field(default=timedelta(days=7))
    forecast_origin_frequency: str = "1h"
    timezone: str = "UTC"
    point_in_time_policy: DatasetPointInTimePolicy = Field(default_factory=DatasetPointInTimePolicy)
    resampling_policy_id: str = "resampling/v1"
    missing_data_policy: str = "mask"
    minimum_coverage: float = Field(default=0.0, ge=0.0, le=1.0)
    source_restrictions: list[str] = Field(default_factory=list)
    entitlement_envelope: dict[str, str] = Field(default_factory=dict)
    split_specs: list[DatasetSplit] = Field(default_factory=list)
    output_format: str = "long"
    ontology_version: str = "energy-ontology/v1"

    @field_validator("timezone")
    @classmethod
    def _timezone_is_honoured(cls, value: str) -> str:
        # Origins are generated and aligned in UTC (see ``_origins``); any other value was
        # accepted and ignored, so ``Europe/Amsterdam`` still produced UTC-midnight origins.
        if str(value).strip().upper() != "UTC":
            raise ValueError(
                "timezone: only 'UTC' is supported; express gas-day or CET origins "
                "through start (e.g. 2026-01-01T05:00:00Z)"
            )
        return "UTC"

    @field_validator("output_format")
    @classmethod
    def _output_format_is_honoured(cls, value: str) -> str:
        if value != "long":
            raise ValueError("output_format: only 'long' is supported")
        return value

    @model_validator(mode="after")
    def validate_service_bounds(self) -> DatasetSpec:
        start = _utc(self.start)
        end = _utc(self.end)
        if end <= start:
            raise ValueError("end must be after start")
        if self.history_lookback < timedelta(0):
            raise ValueError("history_lookback must be non-negative")
        if self.history_lookback > MAX_DATASET_HISTORY_LOOKBACK:
            raise ValueError(
                "history_lookback exceeds the service limit of 3650 days"
            )
        step = _parse_origin_frequency(self.forecast_origin_frequency)
        origin_count = _origin_count(start, end, step)
        if origin_count > MAX_DATASET_ORIGINS:
            raise ValueError(
                "forecast origin count exceeds the service limit of "
                f"{MAX_DATASET_ORIGINS} origins"
            )
        self._validate_splits(start, end)
        return self

    def _validate_splits(self, start: datetime, end: datetime) -> None:
        """Refuse a split specification that cannot govern anything.

        `split_specs` was declared and never read: a caller could name a training window
        and a held-back window, and the build would ignore both in silence. For a
        time-series engineer that is worse than having no split control, because the
        specification looks like it is in force and the resulting dataset is used as
        though the holdout were real.

        These are the checks that make a declaration meaningful without pretending the
        engine enforces a training policy it does not: each split must lie inside the
        dataset's own period, must not be inverted, and must not overlap another split --
        an overlap would put one observation in two roles and is the ordinary way a
        holdout ceases to be held back. Leakage control itself remains the caller's
        responsibility and is reported through `leakage_issues`; what changes here is that
        a nonsense specification is refused instead of ignored.
        """

        if not self.split_specs:
            return

        seen: list[tuple[str, datetime, datetime]] = []
        for split in self.split_specs:
            split_start = _utc(split.start)
            split_end = _utc(split.end)

            if split_end <= split_start:
                raise ValueError(
                    f"split {split.name!r}: end must be after start"
                )
            if split_start < start or split_end > end:
                raise ValueError(
                    f"split {split.name!r}: [{split_start.isoformat()}, "
                    f"{split_end.isoformat()}) lies outside the dataset period "
                    f"[{start.isoformat()}, {end.isoformat()})"
                )
            if split.embargo_before < timedelta(0) or split.gap_after < timedelta(0):
                raise ValueError(
                    f"split {split.name!r}: embargo_before and gap_after must be "
                    "non-negative"
                )

            for other_name, other_start, other_end in seen:
                if split_start < other_end and other_start < split_end:
                    raise ValueError(
                        f"split {split.name!r} overlaps split {other_name!r}; an "
                        "observation cannot belong to two splits, and an overlapping "
                        "holdout is not held back"
                    )
            seen.append((split.name, split_start, split_end))

    def content_hash(self) -> str:
        encoded = json.dumps(self.model_dump(mode="json"), sort_keys=True, default=str).encode(
            "utf-8"
        )
        return hashlib.sha256(encoded).hexdigest()

    def qualified_version(self) -> str:
        return f"{self.dataset_spec_id}@{self.version}@{self.content_hash()[:8]}"


class DatasetEvidenceRecord(BaseModel):
    """One point-in-time evidence record consumed by the builder."""

    record_id: str
    series_id: str
    entity_id: str | None = None
    observed_at: datetime
    available_at: datetime | None = None
    ingested_at: datetime | None = None
    value: float
    unit: str
    currency: str | None = None
    observation_kind: ObservationKind = ObservationKind.ACTUAL
    temporal_integrity: TemporalIntegrityState = TemporalIntegrityState.TEMPORAL_VERIFIED
    source_reference: str = "synthetic"
    forecast_issued_at: datetime | None = None
    forecast_valid_start: datetime | None = None
    forecast_valid_end: datetime | None = None
    quality_state: str = "OBSERVED"
    is_observed: bool = True
    is_imputed: bool = False
    imputation_method: str | None = None
    source_age_seconds: float | None = None
    export_policy: str = "EXPORT_ALLOWED"


@dataclass
class DatasetBuildResult:
    """Immutable materialization result."""

    dataset_snapshot_id: str
    spec: DatasetSpec
    rows: list[dict[str, Any]]
    columns: list[str]
    quality_report: dict[str, Any]
    leakage_issues: list[dict[str, Any]]
    lineage: list[str]
    content_hash: str
    warnings: list[str] = field(default_factory=list)
    trusted_source_ids: list[str] = field(default_factory=list)
    effective_entitlement_envelope: dict[str, Any] | None = None
    resampling_policy: dict[str, Any] | None = None

    def as_metadata(self) -> dict[str, Any]:
        entitlement_envelope = (
            self.effective_entitlement_envelope
            if self.effective_entitlement_envelope is not None
            else _json_safe(self.spec.entitlement_envelope)
        )
        return {
            "dataset_snapshot_id": self.dataset_snapshot_id,
            "dataset_spec_id": self.spec.dataset_spec_id,
            "dataset_spec_version": self.spec.qualified_version(),
            "ontology_version": self.spec.ontology_version,
            "row_count": len(self.rows),
            "column_count": len(self.columns),
            "columns": self.columns,
            "content_hash": self.content_hash,
            "quality_report": self.quality_report,
            "lineage": self.lineage,
            # Leakage warnings carry the offending row, whose timestamps are datetimes;
            # stored as JSON they must be made serializable like ``leakage_issues``.
            "warnings": _json_safe(self.warnings),
            "temporal_integrity": self.quality_report.get("temporal_integrity"),
            "source_cutoff_utc": _json_safe(self.spec.end),
            "entitlement_envelope": _json_safe(entitlement_envelope),
            "trusted_source_ids": list(self.trusted_source_ids),
            "leakage_issues": _json_safe(self.leakage_issues),
            # Which resolved resampling policy actually produced these rows.
            # Recorded for lineage because the requested policy id alone does not
            # prove which registered definition was applied.
            "resampling_policy": _json_safe(self.resampling_policy),
            # What the declared splits actually cover. Without this a caller who named a
            # training and a held-back window had no way to see that both had been
            # ignored: the specification was accepted and the rows carried no marker.
            "split_coverage": self.split_coverage(),
        }

    def split_coverage(self) -> list[dict[str, Any]]:
        """Report how many rows each declared split covers, and which rows belong to none.

        The rows themselves are not reorganised. A dataset is a point-in-time materialised
        table, and regrouping it here would change what the snapshot's content hash
        describes; what a caller needs is to know whether the split it declared actually
        selects anything before it trains on it.
        """

        if not self.spec.split_specs:
            return []

        def observed_at(row: dict[str, Any]) -> datetime | None:
            for key in (
                "forecast_origin",
                "observed_at",
                "available_at",
                "event_time_utc",
                "observed_at_utc",
            ):
                value = row.get(key)
                if isinstance(value, str):
                    try:
                        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
                if isinstance(value, datetime):
                    return value if value.tzinfo else value.replace(tzinfo=UTC)
            return None

        assigned = [False] * len(self.rows)
        report: list[dict[str, Any]] = []
        for split in self.spec.split_specs:
            matched = 0
            for index, row in enumerate(self.rows):
                stamp = observed_at(row)
                if stamp is None:
                    continue
                if split.contains(stamp):
                    matched += 1
                    assigned[index] = True
            report.append(
                {
                    "name": split.name,
                    "start": _json_safe(split.start),
                    "end": _json_safe(split.end),
                    "row_count": matched,
                    "embargo_before_seconds": int(split.embargo_before.total_seconds()),
                    "gap_after_seconds": int(split.gap_after.total_seconds()),
                }
            )

        report.append(
            {
                "name": "(unassigned)",
                "start": None,
                "end": None,
                "row_count": sum(1 for flag in assigned if not flag),
                "embargo_before_seconds": 0,
                "gap_after_seconds": 0,
            }
        )
        return report


FeatureComputer = Callable[
    [FeatureDefinition, dict[str, list[float]], dict[str, Any]], float | None
]


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_origin_frequency(value: str) -> timedelta:
    """Parse the supported positive hourly/daily origin frequency."""

    if not isinstance(value, str):
        raise ValueError("forecast_origin_frequency must be a string")
    normalized = value.strip().lower()
    if len(normalized) < 2 or normalized[-1] not in {"h", "d"}:
        raise ValueError(
            "forecast_origin_frequency must use a positive integer with "
            "suffix 'h' or 'd' (for example, '1h' or '1d')"
        )
    amount_text = normalized[:-1]
    if (
        not amount_text
        or len(amount_text) > MAX_ORIGIN_FREQUENCY_DIGITS
        or not amount_text.isascii()
        or not amount_text.isdecimal()
    ):
        raise ValueError(
            "forecast_origin_frequency must be greater than zero and use "
            "a positive integer with suffix 'h' or 'd'"
        )
    amount = int(amount_text)
    maximum = (
        MAX_ORIGIN_FREQUENCY_HOURS
        if normalized.endswith("h")
        else MAX_ORIGIN_FREQUENCY_DAYS
    )
    if amount <= 0 or amount > maximum:
        raise ValueError("forecast_origin_frequency exceeds the service limit")
    try:
        return timedelta(hours=amount) if normalized.endswith("h") else timedelta(days=amount)
    except OverflowError as exc:
        raise ValueError("forecast_origin_frequency exceeds the service limit") from exc


def _origin_count(start: datetime, end: datetime, step: timedelta) -> int:
    """Return the number of ``start <= origin < end`` points."""

    window = end - start
    quotient, remainder = divmod(window, step)
    return quotient + (1 if remainder else 0)


def _origins(spec: DatasetSpec) -> list[datetime]:
    current = _utc(spec.start)
    end = _utc(spec.end)
    step = _parse_origin_frequency(spec.forecast_origin_frequency)
    origin_count = _origin_count(current, end, step)
    return [current + (step * index) for index in range(origin_count)]


class _RecordIndex:
    """Pre-sorted per-series index for O(log N) point-in-time & target lookups."""

    __slots__ = ("by_series", "ts_by_series", "forecasts")

    def __init__(self, records: list[DatasetEvidenceRecord], *, allow_simulated: bool) -> None:
        buckets: dict[str, list[tuple[datetime, DatasetEvidenceRecord]]] = {}
        forecasts: list[DatasetEvidenceRecord] = []
        for record in records:
            if not allow_simulated and record.observation_kind is ObservationKind.SIMULATED:
                continue
            if record.observation_kind is ObservationKind.FORECAST:
                forecasts.append(record)
            else:
                buckets.setdefault(record.series_id, []).append((_utc(record.observed_at), record))
        self.by_series: dict[str, list[DatasetEvidenceRecord]] = {}
        self.ts_by_series: dict[str, list[datetime]] = {}
        for series_id, items in buckets.items():
            items.sort(key=lambda pair: pair[0])
            self.ts_by_series[series_id] = [pair[0] for pair in items]
            self.by_series[series_id] = [pair[1] for pair in items]
        self.forecasts = forecasts

    def slice_up_to(self, series_id: str, cutoff_utc: datetime) -> list[DatasetEvidenceRecord]:
        timestamps = self.ts_by_series.get(series_id)
        if not timestamps:
            return []
        end = bisect_right(timestamps, cutoff_utc)
        return self.by_series[series_id][:end]

    def slice_window(
        self, series_id: str, start_utc: datetime, end_utc: datetime
    ) -> list[DatasetEvidenceRecord]:
        timestamps = self.ts_by_series.get(series_id)
        if not timestamps:
            return []
        lo = bisect_left(timestamps, start_utc)
        hi = bisect_right(timestamps, end_utc)
        return self.by_series[series_id][lo:hi]


def _as_of_candidates(
    records: list[DatasetEvidenceRecord],
    origin: datetime,
    *,
    spec: DatasetSpec,
    index: _RecordIndex | None = None,
) -> dict[str, list[DatasetEvidenceRecord]]:
    """Group the point-in-time eligible records per series at one origin.

    This is the leakage gate: only records already available at the origin (and
    permitted by the versioned point-in-time policy) are ever offered to the
    resampling step.
    """

    grouped: dict[str, list[DatasetEvidenceRecord]] = {}
    origin_utc = _utc(origin)
    if index is not None:
        # O(log N) slice per series + O(1) dict dedup instead of O(N) scan + list.remove.
        for series_id in index.by_series:
            by_obs: dict[datetime, DatasetEvidenceRecord] = {}
            unkeyed: list[DatasetEvidenceRecord] = []
            for record in index.slice_up_to(series_id, origin_utc):
                if not as_of_eligible(record, origin, policy=spec.point_in_time_policy)[0]:
                    continue
                if record.available_at:
                    obs_ts = _utc(record.observed_at)
                    known = by_obs.get(obs_ts)
                    if known is None or _utc(record.available_at) > _utc(known.available_at):
                        by_obs[obs_ts] = record
                else:
                    unkeyed.append(record)
            items = list(by_obs.values()) + unkeyed
            if items:
                grouped[series_id] = items
        for record in index.forecasts:
            if as_of_eligible(record, origin, policy=spec.point_in_time_policy)[0]:
                grouped.setdefault(record.series_id, []).append(record)
        return grouped

    # Legacy fallback when called directly without a pre-built index.
    latest_version: dict[tuple[str, datetime], DatasetEvidenceRecord] = {}
    for record in records:
        if not as_of_eligible(record, origin, policy=spec.point_in_time_policy)[0]:
            continue
        if (
            not spec.point_in_time_policy.allow_simulated
            and record.observation_kind is ObservationKind.SIMULATED
        ):
            continue
        if record.observation_kind is not ObservationKind.FORECAST and record.available_at:
            key = (record.series_id, _utc(record.observed_at))
            known = latest_version.get(key)
            if known is not None:
                if _utc(record.available_at) <= _utc(known.available_at):
                    continue
                grouped[record.series_id].remove(known)
            latest_version[key] = record
        grouped.setdefault(record.series_id, []).append(record)
    return grouped


def _records_by_series(
    records: list[DatasetEvidenceRecord], origin: datetime, *, spec: DatasetSpec
) -> dict[str, DatasetEvidenceRecord | None]:
    """Select one eligible record per series without applying resampling.

    Retained for callers that only need the point-in-time gate; the builder
    itself resolves values through ``_select_series_values`` so the resolved
    resampling policy has runtime effect.
    """

    selected: dict[str, DatasetEvidenceRecord | None] = {}
    for series_id, candidates in _as_of_candidates(records, origin, spec=spec).items():
        forecasts = [
            record
            for record in candidates
            if record.observation_kind is ObservationKind.FORECAST
            and spec.point_in_time_policy.allow_forecast_vintages
        ]
        if forecasts:
            selected[series_id] = forecast_vintage_at(forecasts=forecasts, cutoff=origin)
        else:
            selected[series_id] = max(
                candidates, key=lambda item: _utc(item.observed_at)
            )
    return selected


def _select_series_values(
    records: list[DatasetEvidenceRecord],
    origin: datetime,
    *,
    spec: DatasetSpec,
    resampling_policy: ResamplingPolicy,
    index: _RecordIndex | None = None,
) -> dict[str, DatasetEvidenceRecord | None]:
    """Resolve one value per series at ``origin`` under the resolved policy.

    Forecast vintages keep their versioned latest-available-at-origin semantics
    (the policy's ``forecast_vintage_selection`` is validated by the caller).
    Everything else is resolved by ``bounded_resample``, so
    ``maximum_carry_seconds``, the carry-forward choice, and the missing-data
    policy have real effect: a value older than the declared bound is masked
    instead of silently carried into the dataset.
    """

    selected: dict[str, DatasetEvidenceRecord | None] = {}
    for series_id, candidates in _as_of_candidates(
        records, origin, spec=spec, index=index
    ).items():
        forecasts = [
            record
            for record in candidates
            if record.observation_kind is ObservationKind.FORECAST
            and spec.point_in_time_policy.allow_forecast_vintages
        ]
        if forecasts:
            horizon_end = origin + timedelta(hours=max(1, spec.horizon_hours))
            selected[series_id] = forecast_vintage_at(
                forecasts=forecasts,
                cutoff=origin,
                valid_start=origin,
                valid_end=horizon_end,
            )
            continue
        resampled = bounded_resample(
            [
                ResampledValue(
                    timestamp=record.observed_at,
                    value=record.value,
                    is_observed=record.is_observed and not record.is_imputed,
                    quality_state=record.quality_state,
                )
                for record in candidates
            ],
            [origin],
            resampling_policy,
        )[0]
        if resampled is None:
            selected[series_id] = None
            continue
        by_timestamp = {_utc(record.observed_at): record for record in candidates}
        source_record = by_timestamp.get(_utc(resampled.timestamp)) or max(
            candidates, key=lambda item: _utc(item.observed_at)
        )
        selected[series_id] = source_record.model_copy(
            update={
                "value": resampled.value,
                "observed_at": resampled.timestamp,
                "is_observed": resampled.is_observed,
                "is_imputed": resampled.is_imputed,
                "imputation_method": resampled.imputation_method,
                "quality_state": resampled.quality_state,
                # A value produced by bounded carry-forward is available at the
                # origin but was not observed at it, so it can never claim
                # verified temporal integrity.
                "temporal_integrity": (
                    TemporalIntegrityState.TEMPORAL_APPROXIMATE
                    if resampled.is_imputed
                    else source_record.temporal_integrity
                ),
            }
        )
    return selected


def _feature_temporal_integrity(
    selected: dict[str, DatasetEvidenceRecord | None],
    dependency_ids: list[str],
) -> str:
    """Propagate the weakest temporal integrity of the inputs actually used."""

    states: list[str] = []
    for series_id in dependency_ids:
        record = selected.get(series_id)
        if record is None:
            return TemporalIntegrityState.TEMPORAL_INSUFFICIENT.value
        states.append(str(record.temporal_integrity.value))
    if any(state == TemporalIntegrityState.TEMPORAL_INSUFFICIENT.value for state in states):
        return TemporalIntegrityState.TEMPORAL_INSUFFICIENT.value
    if any(state == TemporalIntegrityState.TEMPORAL_APPROXIMATE.value for state in states):
        return TemporalIntegrityState.TEMPORAL_APPROXIMATE.value
    return TemporalIntegrityState.TEMPORAL_VERIFIED.value


def _weakest_integrity(states: list[str]) -> str:
    for weakest in (
        TemporalIntegrityState.TEMPORAL_INSUFFICIENT.value,
        TemporalIntegrityState.TEMPORAL_APPROXIMATE.value,
    ):
        if weakest in states:
            return weakest
    return TemporalIntegrityState.TEMPORAL_VERIFIED.value


def _compute_builtin_feature(
    feature: FeatureDefinition,
    series_values: dict[str, list[float]],
    context: dict[str, Any],
) -> float | None:
    feature_id = feature.feature_id
    if feature_id == "NBP_TTF_DA_SPREAD":
        nbp = series_values.get("market.price.NBP.DAY_AHEAD", [])
        ttf = series_values.get("market.price.TTF.DAY_AHEAD", [])
        if not nbp or not ttf or nbp[-1] is None or ttf[-1] is None:
            return None
        return round(float(nbp[-1]) - float(ttf[-1]), 4)
    if feature_id == "ROUTE_MARGIN":
        price = series_values.get("market.price.NBP.DAY_AHEAD", [])
        cost = context.get("route_cost_gbp_mwh")
        if not price or price[-1] is None or cost is None:
            return None
        return round(float(price[-1]) - float(cost), 4)
    return None


def _target_series_ids(target: TargetDefinition) -> list[str]:
    """Map a semantic target metric to canonical series ids.

    Keep this mapping explicit and versioned with TargetDefinition; it is a
    label-calculation contract, not implicit string matching.
    """

    metric = str(target.metric).strip().upper()
    if metric == "NBP_DA_PRICE_D1":
        return ["market.price.NBP.DAY_AHEAD"]
    if metric == "TTF_DA_PRICE_D1":
        return ["market.price.TTF.DAY_AHEAD"]
    if metric == "NBP_TTF_SPREAD_D1":
        return ["market.price.NBP.DAY_AHEAD", "market.price.TTF.DAY_AHEAD"]
    return [target.metric]


def _compute_target_value(
    target: TargetDefinition,
    records: list[DatasetEvidenceRecord],
    origin: datetime,
    *,
    allow_simulated: bool = False,
    index: _RecordIndex | None = None,
) -> tuple[float | None, list[str], bool]:
    """Compute a realized target label strictly after origin + horizon.

    Target realization is intentionally future knowledge used only in the
    target column; feature construction is point-in-time and never sees it.
    Simulated inputs are allowed only when the versioned point-in-time policy
    explicitly opts in, and the resulting label is flagged as simulated.
    """

    allowed_kinds = {ObservationKind.ACTUAL}
    if allow_simulated:
        allowed_kinds.add(ObservationKind.SIMULATED)
    delta = _target_delta(target)
    threshold = _utc(origin) + delta
    # Upper-bound lag window prevents a long holiday or missing gap from silently
    # labelling a target with a price observed weeks or months in the future.
    upper_bound = threshold + max(delta * 4, timedelta(days=7))
    series_ids = _target_series_ids(target)
    if index is not None:
        candidates = [
            record
            for sid in series_ids
            for record in index.slice_window(sid, threshold, upper_bound)
            if record.observation_kind in allowed_kinds
        ]
    else:
        candidates = [
            record
            for record in records
            if record.series_id in series_ids
            and record.observation_kind in allowed_kinds
            and threshold <= _utc(record.observed_at) <= upper_bound
        ]
    if not candidates:
        return None, [], False

    def _latest_revision(items: list[DatasetEvidenceRecord]) -> DatasetEvidenceRecord:
        epoch_min = datetime.min.replace(tzinfo=UTC)
        return max(
            items,
            key=lambda item: (
                _utc(item.available_at) if item.available_at is not None else epoch_min
            ),
        )

    if len(series_ids) == 2:
        left_series, right_series = series_ids
        left_by_ts: dict[datetime, list[DatasetEvidenceRecord]] = {}
        right_by_ts: dict[datetime, list[DatasetEvidenceRecord]] = {}
        for record in candidates:
            ts = _utc(record.observed_at)
            if record.series_id == left_series:
                left_by_ts.setdefault(ts, []).append(record)
            elif record.series_id == right_series:
                right_by_ts.setdefault(ts, []).append(record)
        common_ts = sorted(set(left_by_ts) & set(right_by_ts))
        if not common_ts:
            return None, [], False
        matched_ts = common_ts[0]
        left = _latest_revision(left_by_ts[matched_ts])
        right = _latest_revision(right_by_ts[matched_ts])
        value = round(float(left.value) - float(right.value), 4)
        simulated = (
            left.observation_kind is ObservationKind.SIMULATED
            or right.observation_kind is ObservationKind.SIMULATED
        )
        return value, [left.source_reference, right.source_reference], simulated
    earliest_ts = min(_utc(record.observed_at) for record in candidates)
    selected = _latest_revision(
        [record for record in candidates if _utc(record.observed_at) == earliest_ts]
    )
    return (
        selected.value,
        [selected.source_reference],
        selected.observation_kind is ObservationKind.SIMULATED,
    )


_HORIZON_PATTERN = re.compile(r"^(?:(?P<n1>[0-9]+)(?P<u1>[hd])|(?P<u2>[hd])(?P<n2>[0-9]+))$")


def _target_delta(target: TargetDefinition) -> timedelta:
    """Parse a target horizon: ``"6h"``/``"1d"`` or the catalog's ``"H1"``/``"D1"`` form.

    Anything else is refused. The previous parser read only a lower-case ``h``/``d``
    suffix and fell back to one hour for every other string, so the seeded ``"D1"``
    targets were silently labelled one *hour* after the origin rather than one day.
    """

    text = str(target.horizon).strip().lower()
    match = _HORIZON_PATTERN.match(text)
    if match is None:
        raise ValueError(
            f"target {target.target_id}: horizon {str(target.horizon)[:32]!r} must look like "
            "'6h', '1d', 'H6' or 'D1'"
        )
    amount = int(match.group("n1") or match.group("n2"))
    unit = match.group("u1") or match.group("u2")
    if amount <= 0:
        raise ValueError(f"target {target.target_id}: horizon must be positive")
    return timedelta(hours=amount) if unit == "h" else timedelta(days=amount)


def build_dataset(
    spec: DatasetSpec,
    records: list[DatasetEvidenceRecord],
    features: dict[str, FeatureDefinition],
    targets: dict[str, TargetDefinition],
    resampling_policy: ResamplingPolicy,
    *,
    feature_computers: dict[str, FeatureComputer] | None = None,
    snapshot_id: str | None = None,
) -> DatasetBuildResult:
    """Build a point-in-time dataset and return an immutable result."""

    issues = []
    if spec.minimum_coverage < 0 or spec.minimum_coverage > 1:
        issues.append("minimum_coverage must be between 0 and 1")
    for feature_id in spec.feature_ids:
        if feature_id not in features:
            issues.append(f"unknown feature_id: {feature_id}")
    for target_id in spec.target_ids:
        if target_id not in targets:
            issues.append(f"unknown target_id: {target_id}")
            continue
        try:
            _target_delta(targets[target_id])
        except ValueError as exc:
            issues.append(str(exc))
    overlap = set(spec.feature_ids) & set(spec.target_ids)
    if overlap:
        issues.append(f"target ids used as features: {sorted(overlap)}")
    for feature_id in spec.feature_ids:
        if feature_id in features and is_declarative(features[feature_id]):
            try:
                validate_declarative_feature(features[feature_id])
            except ValueError as exc:
                issues.append(str(exc))
    if issues:
        raise ValueError("; ".join(issues))

    origins = _origins(spec)
    rows: list[dict[str, Any]] = []
    lineage = [record.source_reference for record in records]
    validator = LeakageValidator(mode=spec.point_in_time_policy.mode.value)
    computers = feature_computers or {}

    # Pre-sort records by series and observed_at once so per-origin point-in-time
    # selection and target labeling scale in O(log N) instead of O(N_origins * N_records).
    record_index = _RecordIndex(
        records, allow_simulated=spec.point_in_time_policy.allow_simulated
    )

    # Point-in-time selections keyed by cutoff: a lag or rolling window at one origin reads
    # the cutoffs earlier origins already resolved.
    selections: dict[datetime, dict[str, DatasetEvidenceRecord | None]] = {}

    def select_at(cutoff: datetime) -> dict[str, DatasetEvidenceRecord | None]:
        if cutoff not in selections:
            selections[cutoff] = _select_series_values(
                records,
                cutoff,
                spec=spec,
                resampling_policy=resampling_policy,
                index=record_index,
            )
        return selections[cutoff]

    for origin in origins:
        selected = select_at(origin)
        series_values: dict[str, list[float | None]] = {}
        for series_id, record in selected.items():
            series_values.setdefault(series_id, []).append(
                record.value if record is not None else None
            )
        for feature_id in spec.feature_ids:
            feature = features[feature_id]
            values = {
                series_id: series_values.get(series_id, [None])
                for series_id in feature.input_dependencies
            }
            computer = computers.get(feature_id)
            used = [selected]
            if computer:
                value = computer(feature, values, {})
            elif is_declarative(feature):
                used = [select_at(origin - offset) for offset in cutoff_offsets(feature)]

                def value_at(offset: timedelta, _origin: datetime = origin) -> dict:
                    chosen = select_at(_origin - offset)
                    return {
                        series_id: record.value if record is not None else None
                        for series_id, record in chosen.items()
                    }

                value = apply_transform(feature, value_at)
            else:
                value = _compute_builtin_feature(feature, values, {})
            row_source_refs = sorted(
                {
                    record.source_reference
                    for chosen in used
                    for series_id in feature.input_dependencies
                    if (record := chosen.get(series_id)) is not None
                }
            )
            contributing_records = [
                record
                for chosen in used
                for series_id in feature.input_dependencies
                if (record := chosen.get(series_id)) is not None
            ]
            contributing_available = [
                _utc(record.available_at)
                for record in contributing_records
                if record.available_at is not None
            ]
            row_available_at = max(contributing_available) if contributing_available else origin
            any_imputed = any(record.is_imputed for record in contributing_records)
            if value is None:
                row_quality = "MISSING"
            elif any_imputed:
                row_quality = next(
                    (
                        record.quality_state
                        for record in contributing_records
                        if record.is_imputed and record.quality_state
                    ),
                    "FORWARD_FILLED",
                )
            else:
                row_quality = "OBSERVED"
            row = {
                "forecast_origin": origin,
                "feature_id": feature_id,
                "value": value,
                "unit": feature.output_unit,
                "availability_class": feature.availability_class.value,
                "is_observed": value is not None and not any_imputed,
                "is_imputed": any_imputed,
                "quality_state": row_quality,
                "available_at": row_available_at,
                "temporal_integrity": _weakest_integrity(
                    [
                        _feature_temporal_integrity(chosen, feature.input_dependencies)
                        for chosen in used
                    ]
                ),
                "source_refs": row_source_refs,
            }
            rows.append(row)
        for target_id in spec.target_ids:
            target = targets[target_id]
            target_value, source_refs, is_simulated = _compute_target_value(
                target,
                records,
                origin,
                allow_simulated=spec.point_in_time_policy.allow_simulated,
                index=record_index,
            )
            rows.append(
                {
                    "forecast_origin": origin,
                    "target_id": target_id,
                    "target_value": target_value,
                    "unit": target.unit,
                    "is_observed": target_value is not None,
                    "is_simulated": is_simulated,
                    "quality_state": "OBSERVED" if target_value is not None else "MISSING",
                    "available_at": origin,
                    "temporal_integrity": "TEMPORAL_VERIFIED",
                    "source_refs": source_refs,
                }
            )

    leakage = validator.validate(rows, target_ids=set(spec.target_ids))
    leakage_issues = [issue.as_dict() for issue in leakage]
    blockers = [issue for issue in leakage_issues if issue["severity"] == "BLOCKER"]
    warnings = [issue for issue in leakage_issues if issue["severity"] == "WARNING"]

    quality = _quality_report(spec, rows, records, origins)
    content_hash = _hash_rows(rows, spec)
    resolved_snapshot_id = snapshot_id or (
        f"dataset-snapshot-{content_hash[:12]}-{spec.dataset_spec_id}"
    )

    result = DatasetBuildResult(
        dataset_snapshot_id=resolved_snapshot_id,
        spec=spec,
        rows=rows,
        columns=sorted({key for row in rows for key in row}),
        quality_report=quality,
        leakage_issues=leakage_issues,
        lineage=list(dict.fromkeys(lineage)),
        content_hash=content_hash,
        resampling_policy={
            "policy_id": resampling_policy.policy_id,
            "content_hash": resampling_policy.content_hash(),
            "qualified_version": resampling_policy.qualified_version(),
            "supported": True,
        },
        warnings=[
            # A STRICT build has no mode warning; it must not leave a ``None`` entry.
            *(
                [f"EXPLORATORY_DATASET:{spec.point_in_time_policy.mode.value}"]
                if spec.point_in_time_policy.mode is DatasetMode.EXPLORATORY
                else []
            ),
            *warnings,
        ],
    )
    if blockers and spec.point_in_time_policy.mode is DatasetMode.STRICT:
        result.quality_report["build_blocked"] = True
    return result


def _quality_report(
    spec: DatasetSpec,
    rows: list[dict[str, Any]],
    records: list[DatasetEvidenceRecord],
    origins: list[datetime],
) -> dict[str, Any]:
    total = len(rows)
    observed = sum(1 for row in rows if row.get("is_observed"))
    missing = total - observed
    temporal_states = {str(record.temporal_integrity.value) for record in records}
    return {
        "rows": total,
        "origins": len(origins),
        "observed_values": observed,
        "missing_values": missing,
        "missing_percentage": round(missing / total * 100, 2) if total else 0.0,
        "temporal_integrity": (
            "TEMPORAL_VERIFIED"
            if temporal_states <= {"TEMPORAL_VERIFIED"}
            else "TEMPORAL_APPROXIMATE"
            if "TEMPORAL_INSUFFICIENT" not in temporal_states
            else "TEMPORAL_INSUFFICIENT"
        ),
        "minimum_coverage": spec.minimum_coverage,
        "coverage": round(observed / total, 4) if total else 0.0,
        "build_blocked": False,
        "source_count": len({record.source_reference for record in records}),
        "embargo_before": (
            spec.split_policy.embargo_before.isoformat()
            if getattr(spec, "split_policy", None) is not None
            and getattr(spec.split_policy, "embargo_before", None) is not None
            else None
        ),
        "gap_after_hours": (
            spec.split_policy.gap_after.total_seconds() / 3600.0
            if getattr(spec, "split_policy", None) is not None
            and getattr(spec.split_policy, "gap_after", None) is not None
            else None
        ),
    }


def _hash_rows(rows: list[dict[str, Any]], spec: DatasetSpec) -> str:
    payload = {"spec": spec.qualified_version(), "rows": rows}
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
