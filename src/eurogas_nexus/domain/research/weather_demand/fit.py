"""Fitting: the calendar baseline, the ridge candidate and expanding out-of-sample selection."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from eurogas_nexus.domain.market.gas_day import (
    gas_day_start_for_date,
)
from eurogas_nexus.domain.ontology.vocabulary import (
    TemperatureInputType,
)
from eurogas_nexus.domain.research.weather_demand._common import (
    BASELINE_METHOD_VERSION,
    CALENDAR_FEATURE_METHOD,
    DEMAND_MODEL_METHOD_VERSION,
    DEMAND_TARGET_LABEL_METHOD_VERSION,
    MAX_FEATURE_ROWS,
    MAX_TARGET_ROWS,
    RESIDUAL_INTERVAL_METHOD_VERSION,
    AmbiguousWeatherInputError,
    DemandTargetLabelBasis,
    DemandTargetLabelBasisError,
    MissingNumpyError,
    ModelKind,
    ModelSelectionStatus,
    ModelUseStatus,
    PromotionStatus,
    ValidationBasis,
    WeatherDemandInputError,
    _canonical_hash,
)
from eurogas_nexus.domain.research.weather_demand.degree_days import (
    DailyWeatherFeature,
    _format_vintage,
)
from eurogas_nexus.domain.research.weather_demand.models import (
    DemandFoldResult,
    DemandModelPolicy,
    DemandModelResult,
    DemandSelectionEvidence,
    FittedDemandModel,
    ModelMetrics,
    ResidualUncertainty,
    _feature_count,
    _feature_names,
    _fold_win_fraction,
)
from eurogas_nexus.domain.research.weather_demand.targets import (
    DemandTargetLabelEvidence,
    DemandTargetLabelFact,
    DemandTargetRow,
    _label_fact_sort_key,
    _target_label_fact_payload,
)


def _numpy() -> object:
    """Import NumPy lazily and raise the typed dependency failure."""

    try:
        import numpy as np
    except ImportError as exc:
        raise MissingNumpyError() from exc
    return np


def _calendar_values(gas_day: date) -> tuple[float, ...]:
    """Return the frozen annual-harmonic and Monday-reference weekday values."""

    day_of_year = gas_day.timetuple().tm_yday
    theta = 2.0 * math.pi * (day_of_year - 1) / 365.2425
    values = [math.sin(theta), math.cos(theta)]
    weekday = gas_day.weekday()
    values.extend(1.0 if weekday == index else 0.0 for index in range(1, 7))
    return tuple(values)


def _candidate_row(
    gas_day: date, feature: DailyWeatherFeature, policy: DemandModelPolicy
) -> tuple[float, ...] | None:
    """Build one calendar-plus-weather row, or return None for missing weather."""

    values = list(_calendar_values(gas_day))
    for name in policy.weather_features:
        value = feature.value_for(name)
        if value is None:
            return None
        values.append(value)
    return tuple(values)


def _validate_targets(targets: tuple[DemandTargetRow, ...], policy: DemandModelPolicy) -> None:
    """Refuse heterogeneous targets, duplicate revisions and excessive rows."""

    if not targets:
        raise WeatherDemandInputError("at least one actual demand target is required")
    if len(targets) > MAX_TARGET_ROWS:
        raise WeatherDemandInputError("target row budget exceeded")
    seen: set[tuple[date, int]] = set()
    for target in targets:
        if not isinstance(target, DemandTargetRow):
            raise WeatherDemandInputError("unsupported target row type")
        if (
            target.scope is not policy.target_scope
            or target.region != policy.region
            or target.unit != policy.target_unit
        ):
            raise WeatherDemandInputError(
                "target scope, region or native unit does not match the explicit policy"
            )
        if target.label_basis is not policy.target_label_basis:
            raise DemandTargetLabelBasisError(
                "target row label basis does not match the explicit model policy"
            )
        key = (target.gas_day, target.revision)
        if key in seen:
            raise AmbiguousWeatherInputError("duplicate target gas_day/revision")
        seen.add(key)


def _validate_features(
    features: tuple[DailyWeatherFeature, ...], policy: DemandModelPolicy
) -> TemperatureInputType:
    """Refuse mixed provenance and basis/input mismatches before fitting."""

    if not features:
        raise WeatherDemandInputError("at least one weather feature row is required")
    if len(features) > MAX_FEATURE_ROWS:
        raise WeatherDemandInputError("weather feature row budget exceeded")
    input_types: set[TemperatureInputType] = set()
    for feature in features:
        if not isinstance(feature, DailyWeatherFeature):
            raise WeatherDemandInputError("unsupported weather feature row type")
        if feature.feature_policy.region != policy.region:
            raise WeatherDemandInputError(
                "weather feature region does not match the explicit model region"
            )
        if feature.feature_policy_hash != policy.expected_feature_policy.policy_hash:
            raise WeatherDemandInputError(
                "weather feature policy fingerprint does not match the model policy"
            )
        if feature.gas_day_calendar != policy.gas_day_calendar:
            raise WeatherDemandInputError("weather feature calendar differs from policy")
        input_types.add(feature.input_type)
    if len(input_types) != 1:
        raise WeatherDemandInputError("forecast and realized weather features cannot be mixed")
    input_type = next(iter(input_types))
    if (
        policy.validation_basis is ValidationBasis.REALIZED_WEATHER_CALIBRATION
        and input_type is not TemperatureInputType.REALIZED_OBSERVATION
    ):
        raise WeatherDemandInputError("realized calibration requires realized weather features")
    if (
        policy.validation_basis is ValidationBasis.GENUINE_FORECAST_VINTAGE_OOS
        and input_type is not TemperatureInputType.FORECAST_VINTAGE
    ):
        raise WeatherDemandInputError("genuine forecast OOS requires forecast features")
    return input_type


def _resolve_targets(
    targets: tuple[DemandTargetRow, ...], cutoff: datetime
) -> dict[date, DemandTargetRow]:
    """Resolve the latest target revision that was genuinely available at cutoff."""

    grouped: dict[date, list[DemandTargetRow]] = {}
    for target in targets:
        if target.available_at <= cutoff:
            grouped.setdefault(target.gas_day, []).append(target)
    resolved: dict[date, DemandTargetRow] = {}
    for gas_day, rows in grouped.items():
        latest_revision = max(row.revision for row in rows)
        winners = [row for row in rows if row.revision == latest_revision]
        if len(winners) != 1:
            raise AmbiguousWeatherInputError("ambiguous latest target revision at cutoff")
        resolved[gas_day] = winners[0]
    return resolved


def _training_target_facts(
    rows: tuple[TrainingRow, ...], policy: DemandModelPolicy
) -> tuple[DemandTargetLabelFact, ...]:
    """Return complete facts for the target revisions used by one model/fold."""

    if policy.target_label_basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
        if any(
            target.label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT
            for _, _, target, _ in rows
        ):
            raise DemandTargetLabelBasisError(
                "actual-receipt training cannot consume a nondefault row label basis"
            )
        return ()
    facts: list[DemandTargetLabelFact] = []
    for _, _, target, _ in rows:
        if target.label_basis is not policy.target_label_basis:
            raise DemandTargetLabelBasisError(
                "training target label basis does not match the explicit model policy"
            )
        facts.append(DemandTargetLabelFact.from_row(target))
    return tuple(sorted(facts, key=_label_fact_sort_key))


def _validate_target_label_clock_order(rows: tuple[DemandTargetRow, ...]) -> None:
    """Refuse equal or inverted effective label clocks within one gas day.

    The explicit provider-applicability clock is the effective clock. The derived
    integer revision rank may be used for selection only when it increases
    monotonically with that clock for every analysis-admitted revision.
    """

    by_clock: dict[datetime, DemandTargetRow] = {}
    for row in rows:
        if row.label_at is None:
            raise DemandTargetLabelBasisError(
                "retrospective target selection requires an explicit label clock"
            )
        previous = by_clock.get(row.label_at)
        if previous is not None and (
            previous.revision != row.revision
            or previous.revision_id != row.revision_id
        ):
            raise AmbiguousWeatherInputError(
                "equal effective label clocks for competing target publications "
                "at the requested cutoff"
            )
        by_clock[row.label_at] = row

    ordered = sorted(rows, key=lambda row: (row.revision, row.revision_id))
    for previous, current in zip(ordered[:-1], ordered[1:], strict=True):
        if previous.label_at is None or current.label_at is None:
            raise DemandTargetLabelBasisError(
                "retrospective target selection requires an explicit label clock"
            )
        if current.label_at <= previous.label_at:
            raise DemandTargetLabelBasisError(
                "target revision rank must increase monotonically with the "
                "effective label clock for each gas day"
            )


def _resolve_targets_for_policy(
    targets: tuple[DemandTargetRow, ...],
    cutoff: datetime,
    policy: DemandModelPolicy,
) -> dict[date, DemandTargetRow]:
    """Resolve target revisions by the policy's explicit effective label clock.

    Default ``ACTUAL_RECEIPT`` is exactly the legacy selector. The research basis
    first applies the actual-receipt analysis gate, then the requested cutoff on
    the separate provider-applicability clock. All revisions remain inputs; only
    the eligible maximum derived revision rank is selected for one gas day. The
    derived rank is admitted only when it agrees monotonically with the explicit
    clock among every analysis-as-of-admitted revision for that gas day.
    """

    if policy.target_label_basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
        if any(
            target.label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT
            for target in targets
        ):
            raise DemandTargetLabelBasisError(
                "actual-receipt selection cannot consume a nondefault row label basis"
            )
        admitted = tuple(
            target
            for target in targets
            if target.available_at <= policy.validation_as_of
        )
        return _resolve_targets(admitted, cutoff)

    admitted_by_day: dict[date, list[DemandTargetRow]] = {}
    for target in targets:
        if target.label_basis is not policy.target_label_basis:
            raise DemandTargetLabelBasisError(
                "target row label basis does not match the explicit model policy"
            )
        if target.label_at is None:
            raise DemandTargetLabelBasisError(
                "retrospective target selection requires an explicit label clock"
            )
        if target.available_at > policy.validation_as_of:
            continue
        admitted_by_day.setdefault(target.gas_day, []).append(target)

    resolved: dict[date, DemandTargetRow] = {}
    for gas_day, admitted_rows in admitted_by_day.items():
        _validate_target_label_clock_order(tuple(admitted_rows))
        rows = [
            row
            for row in admitted_rows
            if row.label_at is not None and row.label_at <= cutoff
        ]
        if not rows:
            continue
        latest_revision = max(row.revision for row in rows)
        winners = [row for row in rows if row.revision == latest_revision]
        if len(winners) != 1:
            raise AmbiguousWeatherInputError("ambiguous latest target revision at cutoff")
        resolved[gas_day] = winners[0]
    return resolved


def _build_target_label_evidence(
    targets: tuple[DemandTargetRow, ...], policy: DemandModelPolicy
) -> DemandTargetLabelEvidence | None:
    """Build complete nondefault label evidence or return None for the default."""

    if policy.target_label_basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
        return None
    admitted = [target for target in targets if target.available_at <= policy.validation_as_of]
    facts = tuple(
        sorted(
            (DemandTargetLabelFact.from_row(target) for target in admitted),
            key=_label_fact_sort_key,
        )
    )
    final_truth_rows = _resolve_targets_for_policy(
        targets, policy.validation_as_of, policy
    )
    final_truth = tuple(
        sorted(
            (DemandTargetLabelFact.from_row(target) for target in final_truth_rows.values()),
            key=_label_fact_sort_key,
        )
    )
    return DemandTargetLabelEvidence(
        basis=policy.target_label_basis,
        policy_hash=policy.target_label_policy_hash,
        analysis_as_of=policy.validation_as_of,
        revision_facts=facts,
        final_truth=final_truth,
    )


def _pick_feature(
    features: tuple[DailyWeatherFeature, ...],
    gas_day: date,
    cutoff: datetime,
    input_type: TemperatureInputType,
) -> DailyWeatherFeature | None:
    """Select one latest available feature row for a day without fill-forward."""

    eligible = [
        feature
        for feature in features
        if feature.gas_day == gas_day
        and feature.input_type is input_type
        and feature.available_at <= cutoff
        and feature.prediction_origin <= cutoff
    ]
    if not eligible:
        return None
    best_key = max((feature.available_at, feature.prediction_origin) for feature in eligible)
    winners = [
        feature
        for feature in eligible
        if (feature.available_at, feature.prediction_origin) == best_key
    ]
    if len(winners) != 1:
        raise AmbiguousWeatherInputError(
            "multiple equally available weather features for one gas day"
        )
    return winners[0]


TrainingRow = tuple[date, float, DemandTargetRow, DailyWeatherFeature]


def _prepare_training(
    targets: tuple[DemandTargetRow, ...],
    features: tuple[DailyWeatherFeature, ...],
    policy: DemandModelPolicy,
    cutoff: datetime,
    *,
    before_day: date | None = None,
) -> tuple[TrainingRow, ...]:
    """Apply target/weather cutoff filters before any transform or feature use."""

    resolved_targets = _resolve_targets_for_policy(targets, cutoff, policy)
    input_type = features[0].input_type
    rows: list[TrainingRow] = []
    for gas_day in sorted(resolved_targets):
        if before_day is not None and gas_day >= before_day:
            continue
        target = resolved_targets[gas_day]
        end = gas_day_start_for_date(gas_day + timedelta(days=1), policy.gas_day_calendar)
        if end > cutoff:
            continue
        feature = _pick_feature(features, gas_day, cutoff, input_type)
        if feature is None:
            continue
        if any(feature.value_for(name) is None for name in policy.weather_features):
            continue
        rows.append((gas_day, target.value, target, feature))
        if len(rows) > policy.max_training_rows:
            raise WeatherDemandInputError("training row budget exceeded")
    return tuple(rows)


def _training_provenance(
    rows: tuple[TrainingRow, ...],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Return sorted source, revision and weather-vintage identities."""

    sources: set[str] = set()
    revisions: set[str] = set()
    vintages: set[str] = set()
    for _, _, target, feature in rows:
        sources.update((target.source_ref, feature.source_ref))
        revisions.add(target.revision_id)
        if feature.forecast_vintage is not None:
            vintages.add(_format_vintage(feature.forecast_vintage))
    return tuple(sorted(sources)), tuple(sorted(revisions)), tuple(sorted(vintages))


def _base_payload(
    policy: DemandModelPolicy,
    kind: ModelKind,
    cutoff: datetime,
    rows: tuple[TrainingRow, ...],
) -> dict[str, object]:
    """Build the shared canonical model-hash fields."""

    sources, revisions, vintages = _training_provenance(rows)
    payload: dict[str, object] = {
        "method_version": DEMAND_MODEL_METHOD_VERSION,
        "model_version": policy.model_version,
        "kind": kind.value,
        "target_scope": policy.target_scope.value,
        "region": policy.region,
        "target_unit": policy.target_unit,
        "gas_day_calendar": policy.gas_day_calendar,
        "feature_policy_hash": policy.expected_feature_policy.policy_hash,
        "training_cutoff": cutoff.isoformat(),
        "calendar_method": CALENDAR_FEATURE_METHOD,
        "training_rows": len(rows),
        "source_refs": list(sources),
        "target_revision_ids": list(revisions),
        "weather_vintage_ids": list(vintages),
        "validation_basis": policy.validation_basis.value,
    }
    if policy.target_label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT:
        payload["target_label_method"] = DEMAND_TARGET_LABEL_METHOD_VERSION
        payload["target_label_basis"] = policy.target_label_basis.value
        payload["target_label_policy_hash"] = policy.target_label_policy_hash
        payload["target_label_analysis_as_of"] = policy.validation_as_of.isoformat()
        payload["target_label_facts"] = [
            _target_label_fact_payload(fact)
            for fact in _training_target_facts(rows, policy)
        ]
    return payload


def _fit_baseline(
    rows: tuple[TrainingRow, ...],
    policy: DemandModelPolicy,
    cutoff: datetime,
) -> FittedDemandModel:
    """Fit the explicit month-mean seasonal calendar baseline."""

    if not rows:
        raise WeatherDemandInputError("cannot fit baseline without training rows")
    values_by_month: dict[int, list[float]] = {}
    for gas_day, value, _, _ in rows:
        values_by_month.setdefault(gas_day.month, []).append(value)
    month_means = tuple(
        (month, math.fsum(values) / len(values))
        for month, values in sorted(values_by_month.items())
    )
    overall_mean = math.fsum(row[1] for row in rows) / len(rows)
    sources, revisions, vintages = _training_provenance(rows)
    label_facts = _training_target_facts(rows, policy)
    payload = _base_payload(policy, ModelKind.CALENDAR_BASELINE, cutoff, rows)
    payload.update(
        {
            "month_means": [[month, value] for month, value in month_means],
            "overall_mean": overall_mean,
        }
    )
    return FittedDemandModel(
        kind=ModelKind.CALENDAR_BASELINE,
        model_version=policy.model_version,
        method_version=BASELINE_METHOD_VERSION,
        target_scope=policy.target_scope,
        region=policy.region,
        target_unit=policy.target_unit,
        gas_day_calendar=policy.gas_day_calendar,
        feature_policy_hash=policy.expected_feature_policy.policy_hash,
        training_cutoff=cutoff,
        feature_names=(),
        feature_means=(),
        feature_scales=(),
        coefficients=(),
        intercept=0.0,
        month_means=month_means,
        overall_mean=overall_mean,
        ridge_lambda=None,
        calendar_method=CALENDAR_FEATURE_METHOD,
        training_rows=len(rows),
        source_refs=sources,
        target_revision_ids=revisions,
        weather_vintage_ids=vintages,
        validation_basis=policy.validation_basis,
        use_status=ModelUseStatus.CALENDAR_BASELINE_REFERENCE,
        model_hash=_canonical_hash(payload),
        target_label_basis=policy.target_label_basis,
        target_label_policy_hash=(
            policy.target_label_policy_hash
            if policy.target_label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT
            else None
        ),
        target_label_facts=label_facts,
    )


def _fit_candidate(
    rows: tuple[TrainingRow, ...],
    policy: DemandModelPolicy,
    cutoff: datetime,
) -> FittedDemandModel | None:
    """Fit the standardized weather-plus-calendar ridge candidate via NumPy SVD."""

    if not rows:
        return None
    np = _numpy()
    feature_names = _feature_names(policy)
    if len(feature_names) > policy.max_features:
        raise WeatherDemandInputError("candidate feature budget exceeded")
    matrix_rows: list[tuple[float, ...]] = []
    targets: list[float] = []
    for gas_day, value, _, feature in rows:
        vector = _candidate_row(gas_day, feature, policy)
        if vector is None:
            continue
        matrix_rows.append(vector)
        targets.append(value)
    if not matrix_rows:
        return None
    matrix = np.asarray(matrix_rows, dtype=float)
    target_array = np.asarray(targets, dtype=float)
    means = matrix.mean(axis=0)
    scales = matrix.std(axis=0)
    scales = np.where(scales > 0.0, scales, 1.0)
    standardized = (matrix - means) / scales
    design = np.column_stack((np.ones(len(matrix_rows)), standardized))
    # Penalize standardized feature coefficients only; the intercept stays free.
    penalty = math.sqrt(policy.ridge_lambda) * np.eye(len(feature_names) + 1)
    penalty[0, 0] = 0.0
    augmented = np.vstack((design, penalty))
    augmented_target = np.concatenate((target_array, np.zeros(len(feature_names) + 1)))
    solution = np.linalg.lstsq(augmented, augmented_target, rcond=None)[0]
    if not np.all(np.isfinite(solution)):
        raise WeatherDemandInputError("ridge solver produced non-finite coefficients")
    intercept = float(solution[0])
    coefficients = tuple(float(value) for value in solution[1:])
    feature_means = tuple(float(value) for value in means)
    feature_scales = tuple(float(value) for value in scales)
    sources, revisions, vintages = _training_provenance(rows)
    label_facts = _training_target_facts(rows, policy)
    payload = _base_payload(policy, ModelKind.WEATHER_CALENDAR_RIDGE, cutoff, rows)
    payload.update(
        {
            "feature_names": list(feature_names),
            "feature_means": list(feature_means),
            "feature_scales": list(feature_scales),
            "intercept": intercept,
            "coefficients": list(coefficients),
            "ridge_lambda": policy.ridge_lambda,
        }
    )
    return FittedDemandModel(
        kind=ModelKind.WEATHER_CALENDAR_RIDGE,
        model_version=policy.model_version,
        method_version=DEMAND_MODEL_METHOD_VERSION,
        target_scope=policy.target_scope,
        region=policy.region,
        target_unit=policy.target_unit,
        gas_day_calendar=policy.gas_day_calendar,
        feature_policy_hash=policy.expected_feature_policy.policy_hash,
        training_cutoff=cutoff,
        feature_names=feature_names,
        feature_means=feature_means,
        feature_scales=feature_scales,
        coefficients=coefficients,
        intercept=intercept,
        month_means=(),
        overall_mean=float(target_array.mean()),
        ridge_lambda=policy.ridge_lambda,
        calendar_method=CALENDAR_FEATURE_METHOD,
        training_rows=len(rows),
        source_refs=sources,
        target_revision_ids=revisions,
        weather_vintage_ids=vintages,
        validation_basis=policy.validation_basis,
        use_status=ModelUseStatus.UNVALIDATED_OOS_RESEARCH_OUTPUT,
        model_hash=_canonical_hash(payload),
        target_label_basis=policy.target_label_basis,
        target_label_policy_hash=(
            policy.target_label_policy_hash
            if policy.target_label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT
            else None
        ),
        target_label_facts=label_facts,
    )


def _predict_baseline(model: FittedDemandModel, gas_day: date) -> float:
    """Predict from the explicit month mean, falling back only to overall mean."""

    for month, value in model.month_means:
        if month == gas_day.month:
            return value
    return model.overall_mean


def _predict_candidate(model: FittedDemandModel, row: tuple[float, ...]) -> float:
    """Apply the frozen training scaler and coefficients to one feature row."""

    total = model.intercept
    for coefficient, mean, scale, value in zip(
        model.coefficients, model.feature_means, model.feature_scales, row, strict=True
    ):
        total += coefficient * ((value - mean) / scale)
    return total


def _metrics(actual: list[float], predicted: list[float]) -> ModelMetrics | None:
    """Calculate aggregate errors only when paired held-out values exist."""

    count = len(actual)
    if count == 0 or len(predicted) != count:
        return None
    errors = [pred - observed for pred, observed in zip(predicted, actual, strict=True)]
    return ModelMetrics(
        mae=math.fsum(abs(error) for error in errors) / count,
        rmse=math.sqrt(math.fsum(error * error for error in errors) / count),
        bias=math.fsum(errors) / count,
        count=count,
    )


def _run_oos(
    targets: tuple[DemandTargetRow, ...],
    features: tuple[DailyWeatherFeature, ...],
    policy: DemandModelPolicy,
) -> tuple[
    tuple[DemandFoldResult, ...],
    ModelMetrics | None,
    ModelMetrics | None,
    float,
    tuple[float, ...],
]:
    """Run deterministic daily expanding folds after the frozen training cutoff."""

    final_truth = _resolve_targets_for_policy(
        targets, policy.validation_as_of, policy
    )
    holdout_days = []
    for gas_day in sorted(final_truth):
        start = gas_day_start_for_date(gas_day, policy.gas_day_calendar)
        end = gas_day_start_for_date(gas_day + timedelta(days=1), policy.gas_day_calendar)
        if start < policy.training_cutoff:
            continue
        if end > policy.validation_as_of:
            continue
        holdout_days.append(gas_day)
    if len(holdout_days) > policy.max_folds:
        holdout_days = holdout_days[-policy.max_folds :]

    input_type = features[0].input_type
    folds: list[DemandFoldResult] = []
    actual_values: list[float] = []
    baseline_values: list[float] = []
    candidate_values: list[float] = []
    residuals: list[float] = []
    for gas_day in holdout_days:
        day_start = gas_day_start_for_date(gas_day, policy.gas_day_calendar)
        if input_type is TemperatureInputType.FORECAST_VINTAGE:
            fold_origin = day_start
            feature = _pick_feature(features, gas_day, fold_origin, input_type)
        else:
            feature = _pick_feature(features, gas_day, policy.validation_as_of, input_type)
            if feature is not None:
                fold_origin = max(day_start, feature.available_at, feature.prediction_origin)
            else:
                fold_origin = day_start
        if feature is None:
            continue
        training = _prepare_training(
            targets,
            features,
            policy,
            fold_origin,
            before_day=gas_day,
        )
        if len(training) < policy.min_training_rows:
            continue
        training_facts = _training_target_facts(training, policy)
        baseline = _fit_baseline(training, policy, fold_origin)
        candidate = _fit_candidate(training, policy, fold_origin)
        if candidate is None:
            continue
        row = _candidate_row(gas_day, feature, policy)
        if row is None:
            continue
        actual = final_truth[gas_day].value
        baseline_prediction = _predict_baseline(baseline, gas_day)
        candidate_prediction = _predict_candidate(candidate, row)
        folds.append(
            DemandFoldResult(
                fold_origin=fold_origin,
                validation_gas_day=gas_day,
                training_rows=len(training),
                actual_value=actual,
                baseline_prediction=baseline_prediction,
                candidate_prediction=candidate_prediction,
                input_type=input_type,
                training_target_facts=training_facts,
            )
        )
        actual_values.append(actual)
        baseline_values.append(baseline_prediction)
        candidate_values.append(candidate_prediction)
        residuals.append(actual - candidate_prediction)

    coverage = len(folds) / len(holdout_days) if holdout_days else 0.0
    return (
        tuple(folds),
        _metrics(actual_values, baseline_values),
        _metrics(actual_values, candidate_values),
        coverage,
        tuple(residuals),
    )


def _estimate_uncertainty(
    selected: FittedDemandModel,
    basis: ValidationBasis,
    residuals: tuple[float, ...],
    policy: DemandModelPolicy,
) -> tuple[ResidualUncertainty | None, str | None]:
    """Return an empirical interval only when held-out residual evidence permits it."""

    if selected.kind is not ModelKind.WEATHER_CALENDAR_RIDGE:
        return None, "SELECTED_MODEL_HAS_NO_HELDOUT_WEATHER_RESIDUALS"
    if basis is ValidationBasis.SYNTHETIC_NOT_REAL:
        return None, "SYNTHETIC_BASIS_HAS_NO_VALIDATED_INTERVAL"
    if len(residuals) < policy.min_residuals_for_interval:
        return (
            None,
            f"INSUFFICIENT_HELDOUT_RESIDUALS:{len(residuals)}<{policy.min_residuals_for_interval}",
        )
    np = _numpy()
    alpha = (1.0 - policy.interval_level) / 2.0
    lower, upper = np.quantile(np.asarray(residuals, dtype=float), [alpha, 1.0 - alpha])
    return (
        ResidualUncertainty(
            level=policy.interval_level,
            lower_offset=float(lower),
            upper_offset=float(upper),
            residual_count=len(residuals),
            method_version=RESIDUAL_INTERVAL_METHOD_VERSION,
        ),
        None,
    )


def fit_weather_demand_model(
    targets: tuple[DemandTargetRow, ...],
    features: tuple[DailyWeatherFeature, ...],
    policy: DemandModelPolicy,
) -> DemandModelResult:
    """Fit and compare the baseline and weather candidate at explicit cutoffs.

    All target revisions and weather rows are filtered by their independent
    availability and prediction origin before transformation. Standardization is
    learned only from each fold's training rows, the intercept is unpenalized,
    and the solver is NumPy ``lstsq`` (SVD), never a hand-rolled matrix inverse.
    Selection is reported as insufficient, baseline-retained, or candidate-selected
    using the policy's measured rule. The result is always research-only.
    """

    _numpy()
    if not isinstance(policy, DemandModelPolicy):
        raise TypeError("policy must be a DemandModelPolicy")
    if (
        policy.target_label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT
        and policy.validation_basis is ValidationBasis.GENUINE_FORECAST_VINTAGE_OOS
    ):
        raise DemandTargetLabelBasisError(
            "retrospective target labels cannot claim genuine forecast-vintage OOS"
        )
    target_rows = tuple(targets)
    feature_rows = tuple(features)
    _validate_targets(target_rows, policy)
    _validate_features(feature_rows, policy)
    if _feature_count(policy) > policy.max_features:
        raise WeatherDemandInputError("candidate feature budget exceeded")
    training = _prepare_training(
        target_rows,
        feature_rows,
        policy,
        policy.training_cutoff,
    )
    if not training:
        raise WeatherDemandInputError("no training rows were available at training_cutoff")

    baseline_model = _fit_baseline(training, policy, policy.training_cutoff)
    candidate_model = _fit_candidate(training, policy, policy.training_cutoff)
    folds, baseline_oos, candidate_oos, coverage, residuals = _run_oos(
        target_rows, feature_rows, policy
    )
    fold_win_fraction = _fold_win_fraction(folds)
    target_label_evidence = _build_target_label_evidence(target_rows, policy)

    status = ModelSelectionStatus.INSUFFICIENT_DATA
    reason = "NO_HELDOUT_FOLDS"
    if len(training) < policy.min_training_rows:
        reason = f"TRAINING_ROWS:{len(training)}<{policy.min_training_rows}"
    elif candidate_model is None:
        reason = "CANDIDATE_NOT_FITTED"
    elif len(folds) < policy.min_validation_folds:
        reason = f"VALIDATION_FOLDS:{len(folds)}<{policy.min_validation_folds}"
    elif len(folds) < policy.min_validation_predictions:
        reason = f"VALIDATION_PREDICTIONS:{len(folds)}<{policy.min_validation_predictions}"
    elif coverage + 1e-12 < policy.min_oos_coverage:
        reason = f"OOS_COVERAGE:{coverage:.4f}<{policy.min_oos_coverage:.4f}"
    elif baseline_oos is None or candidate_oos is None:
        reason = "BASELINE_OR_CANDIDATE_ERROR_NOT_MEASURABLE"
    elif baseline_oos.mae <= 0.0:
        status = ModelSelectionStatus.BASELINE_RETAINED
        reason = "BASELINE_ZERO_ERROR;CANDIDATE_CANNOT_BE_SHOWN_BETTER"
    else:
        improvement = (baseline_oos.mae - candidate_oos.mae) / baseline_oos.mae
        rmse_not_worse = candidate_oos.rmse <= baseline_oos.rmse
        if (
            improvement + 1e-12 >= policy.min_relative_mae_improvement
            and fold_win_fraction + 1e-12 >= policy.min_fold_win_fraction
            and rmse_not_worse
        ):
            status = ModelSelectionStatus.CANDIDATE_SELECTED
            reason = (
                f"MAE_IMPROVEMENT:{improvement:.4f}>={policy.min_relative_mae_improvement:.4f}"
                f";FOLD_WIN_FRACTION:{fold_win_fraction:.4f}"
                f">={policy.min_fold_win_fraction:.4f};RMSE_NOT_WORSE"
            )
        else:
            status = ModelSelectionStatus.BASELINE_RETAINED
            reason = (
                f"MAE_IMPROVEMENT:{improvement:.4f}<{policy.min_relative_mae_improvement:.4f}"
                f" OR FOLD_WIN_FRACTION:{fold_win_fraction:.4f}"
                f"<{policy.min_fold_win_fraction:.4f} OR RMSE_WORSE"
            )

    selected = (
        candidate_model
        if status is ModelSelectionStatus.CANDIDATE_SELECTED and candidate_model is not None
        else baseline_model
    )
    uncertainty, uncertainty_reason = _estimate_uncertainty(
        selected, policy.validation_basis, residuals, policy
    )
    selection_evidence = DemandSelectionEvidence(
        validation_as_of=policy.validation_as_of,
        selected_model_hash=selected.model_hash,
        baseline_model_hash=baseline_model.model_hash,
        candidate_model_hash=(
            candidate_model.model_hash if candidate_model is not None else None
        ),
        selection_status=status,
        selection_reason=reason,
        validation_basis=policy.validation_basis,
        baseline_oos=baseline_oos,
        candidate_oos=candidate_oos,
        fold_count=len(folds),
        fold_win_fraction=fold_win_fraction,
        oos_coverage=coverage,
        residual_count=len(residuals),
        folds=folds,
        uncertainty=uncertainty,
        uncertainty_reason=uncertainty_reason,
        target_label_evidence=target_label_evidence,
        policy_thresholds=(
            ("min_training_rows", float(policy.min_training_rows)),
            ("min_validation_folds", float(policy.min_validation_folds)),
            ("min_validation_predictions", float(policy.min_validation_predictions)),
            ("min_oos_coverage", policy.min_oos_coverage),
            ("min_relative_mae_improvement", policy.min_relative_mae_improvement),
            ("min_fold_win_fraction", policy.min_fold_win_fraction),
            ("min_residuals_for_interval", float(policy.min_residuals_for_interval)),
            ("interval_level", policy.interval_level),
            ("max_training_rows", float(policy.max_training_rows)),
            ("max_folds", float(policy.max_folds)),
            ("max_features", float(policy.max_features)),
            ("ridge_lambda", policy.ridge_lambda),
        ),
    )
    return DemandModelResult(
        baseline_model=baseline_model,
        candidate_model=candidate_model,
        selected_model=selected,
        selection_status=status,
        selection_reason=reason,
        validation_basis=policy.validation_basis,
        folds=folds,
        baseline_oos=baseline_oos,
        candidate_oos=candidate_oos,
        oos_coverage=coverage,
        residual_count=len(residuals),
        uncertainty=uncertainty,
        uncertainty_reason=uncertainty_reason,
        production_promotion=PromotionStatus.NOT_PROMOTED,
        prediction_label="MODEL_OUTPUT",
        selection_evidence=selection_evidence,
    )
