"""Prediction from a selected fitted model, with its evidence re-checked first."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from eurogas_nexus.domain.market.gas_day import (
    gas_day_start_for_date,
)
from eurogas_nexus.domain.ontology.vocabulary import (
    TemperatureInputType,
    WeatherFeature,
)
from eurogas_nexus.domain.research.weather_demand._common import (
    RESIDUAL_INTERVAL_METHOD_VERSION,
    DemandTargetLabelBasis,
    DemandTargetLabelBasisError,
    MissingWeatherFeatureError,
    ModelKind,
    ModelUseStatus,
    NegativeDemandEstimateError,
    RetrospectiveTargetLabelConsumptionError,
    SelectionEvidenceUnavailableError,
    ValidationBasis,
    WeatherDemandInputError,
    WeatherPredictionInputError,
    _utc,
)
from eurogas_nexus.domain.research.weather_demand.degree_days import (
    DailyWeatherFeature,
    ForecastVintageRef,
)
from eurogas_nexus.domain.research.weather_demand.fit import (
    _calendar_values,
    _predict_baseline,
    _predict_candidate,
)
from eurogas_nexus.domain.research.weather_demand.models import (
    DemandModelResult,
    DemandPrediction,
    DemandPredictionInterval,
    DemandPredictionRequest,
    DemandSelectionEvidence,
    FittedDemandModel,
    PredictionFeatureRef,
    _fold_win_fraction,
    _validate_model_target_label_facts,
)
from eurogas_nexus.domain.research.weather_demand.targets import (
    _expected_analysis_final_truth,
)

_WEATHER_COLUMN_TO_FEATURE = {
    "weather_hdd_mean": WeatherFeature.HDD_MEAN,
    "weather_cdd_mean": WeatherFeature.CDD_MEAN,
    "weather_hdd_integral": WeatherFeature.HDD_INTEGRAL,
    "weather_cdd_integral": WeatherFeature.CDD_INTEGRAL,
}


_CALENDAR_FEATURE_NAMES = (
    "calendar_sin_annual",
    "calendar_cos_annual",
    "weekday_tue",
    "weekday_wed",
    "weekday_thu",
    "weekday_fri",
    "weekday_sat",
    "weekday_sun",
)


def _assert_target_label_consistency(
    result: DemandModelResult, evidence: DemandSelectionEvidence
) -> None:
    """Refuse lost, defaulted, mixed or tampered target-label evidence."""

    label_evidence = evidence.target_label_evidence
    models = (result.baseline_model, result.candidate_model, result.selected_model)
    if label_evidence is None:
        for model in models:
            if model is None:
                continue
            if (
                model.target_label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT
                or model.target_label_policy_hash is not None
                or model.target_label_facts
            ):
                raise DemandTargetLabelBasisError(
                    "selection evidence lost a nondefault fitted-model label basis"
                )
        if any(fold.training_target_facts for fold in evidence.folds):
            raise DemandTargetLabelBasisError(
                "selection evidence lost retrospective fold label facts"
            )
        return

    if label_evidence.analysis_as_of != evidence.validation_as_of:
        raise DemandTargetLabelBasisError(
            "target label evidence analysis cutoff differs from selection validation_as_of"
        )
    facts = set(label_evidence.revision_facts)
    final_truth = set(label_evidence.final_truth)
    if any(fact not in facts for fact in final_truth):
        raise DemandTargetLabelBasisError(
            "final target truth is not present in the complete revision facts"
        )
    if label_evidence.final_truth != _expected_analysis_final_truth(
        label_evidence.revision_facts
    ):
        raise DemandTargetLabelBasisError(
            "final target truth must contain exactly the latest eligible revision "
            "for every gas day in the complete revision facts"
        )
    for model in models:
        if model is None:
            continue
        if model.target_label_basis is not label_evidence.basis:
            raise DemandTargetLabelBasisError(
                "fitted-model label basis differs from the selection label evidence"
            )
        if model.target_label_policy_hash != label_evidence.policy_hash:
            raise DemandTargetLabelBasisError(
                "fitted-model label policy hash differs from the selection label evidence"
            )
        _validate_model_target_label_facts(
            basis=model.target_label_basis,
            target_scope=model.target_scope,
            region=model.region,
            target_unit=model.target_unit,
            training_cutoff=model.training_cutoff,
            training_rows=model.training_rows,
            target_revision_ids=tuple(model.target_revision_ids),
            facts=tuple(model.target_label_facts),
        )
        if any(fact not in facts for fact in model.target_label_facts):
            raise DemandTargetLabelBasisError(
                "fitted-model training label facts differ from the complete evidence"
            )
    for fold in evidence.folds:
        fold_facts = tuple(fold.training_target_facts)
        if len(fold_facts) != fold.training_rows:
            raise DemandTargetLabelBasisError(
                "fold training label facts do not match its training row count"
            )
        if len(set(fold_facts)) != len(fold_facts):
            raise DemandTargetLabelBasisError(
                "duplicate fold training label facts are not allowed"
            )
        if any(fact.label_at > fold.fold_origin for fact in fold_facts):
            raise DemandTargetLabelBasisError(
                "fold training label clock follows its fold origin"
            )
        if any(fact not in facts for fact in fold_facts):
            raise DemandTargetLabelBasisError(
                "fold training label facts differ from the complete evidence"
            )


def _assert_result_matches_evidence(
    result: DemandModelResult, evidence: DemandSelectionEvidence
) -> None:
    """Refuse a result whose retained selection evidence no longer describes it."""

    candidate_hash = (
        result.candidate_model.model_hash if result.candidate_model is not None else None
    )
    checks = (
        (
            evidence.selected_model_hash == result.selected_model.model_hash,
            "selection evidence selected-model hash does not match the fitted selected model",
        ),
        (
            evidence.baseline_model_hash == result.baseline_model.model_hash,
            "selection evidence baseline-model hash does not match the fitted baseline model",
        ),
        (
            evidence.candidate_model_hash == candidate_hash,
            "selection evidence candidate-model hash does not match the fitted candidate model",
        ),
        (
            evidence.selection_status is result.selection_status,
            "selection evidence selection status does not match the fitted result",
        ),
        (
            evidence.selection_reason == result.selection_reason,
            "selection evidence selection reason does not match the fitted result",
        ),
        (
            evidence.validation_basis is result.validation_basis,
            "selection evidence validation basis does not match the fitted result",
        ),
        (
            evidence.baseline_oos == result.baseline_oos,
            "selection evidence baseline metrics do not match the fitted result",
        ),
        (
            evidence.candidate_oos == result.candidate_oos,
            "selection evidence candidate metrics do not match the fitted result",
        ),
        (
            evidence.folds == result.folds,
            "selection evidence fold evidence does not match the fitted result",
        ),
        (
            evidence.fold_count == len(result.folds),
            "selection evidence fold count does not match the fitted result",
        ),
        (
            evidence.fold_win_fraction == _fold_win_fraction(result.folds),
            "selection evidence fold-win fraction does not match the fold evidence",
        ),
        (
            evidence.oos_coverage == result.oos_coverage,
            "selection evidence OOS coverage does not match the fitted result",
        ),
        (
            evidence.residual_count == result.residual_count,
            "selection evidence residual count does not match the fitted result",
        ),
        (
            evidence.uncertainty == result.uncertainty,
            "selection evidence uncertainty payload does not match the fitted result",
        ),
        (
            evidence.uncertainty_reason == result.uncertainty_reason,
            "selection evidence uncertainty reason does not match the fitted result",
        ),
    )
    for matches, message in checks:
        if not matches:
            raise WeatherDemandInputError(message)
    _assert_target_label_consistency(result, evidence)


def _require_selection_evidence(
    result: DemandModelResult, prediction_origin: datetime
) -> DemandSelectionEvidence:
    """Refuse unavailable or inconsistent selection evidence before consumption."""

    if not isinstance(result, DemandModelResult):
        raise TypeError("result must be a DemandModelResult")
    evidence = result.selection_evidence
    if evidence is None:
        raise SelectionEvidenceUnavailableError(
            "fitted result has no selection evidence; refusing to consume coefficients"
        )
    origin = _utc(prediction_origin, "prediction_origin")
    if origin < evidence.validation_as_of:
        raise SelectionEvidenceUnavailableError(
            "selected model and interval evidence are unavailable before "
            f"validation_as_of {evidence.validation_as_of.isoformat()}"
        )
    _assert_result_matches_evidence(result, evidence)
    if evidence.target_label_evidence is not None:
        raise RetrospectiveTargetLabelConsumptionError(
            "retrospective provider-applicability target labels are research evidence "
            "only; prediction consumption requires separate label-evidence propagation"
        )
    return evidence


def _validate_prediction_target(
    model: FittedDemandModel, request: DemandPredictionRequest
) -> None:
    """Check the explicit target identity against the frozen fitted model."""

    if request.target_scope is not model.target_scope:
        raise WeatherDemandInputError("prediction target scope does not match the fitted model")
    if request.region != model.region:
        raise WeatherDemandInputError("prediction target region does not match the fitted model")
    if request.target_unit != model.target_unit:
        raise WeatherDemandInputError("prediction native unit does not match the fitted model")
    if request.gas_day_calendar != model.gas_day_calendar:
        raise WeatherDemandInputError("prediction gas-day calendar does not match the fitted model")
    gas_day_end = gas_day_start_for_date(
        request.gas_day + timedelta(days=1), request.gas_day_calendar
    )
    if gas_day_end <= request.prediction_origin:
        raise WeatherDemandInputError(
            "prediction gas day is already complete at the explicit prediction origin"
        )


def _validate_forecast_feature(
    model: FittedDemandModel,
    request: DemandPredictionRequest,
    feature: DailyWeatherFeature,
) -> ForecastVintageRef:
    """Validate point-in-time forecast evidence without requiring past validity."""

    if feature.gas_day != request.gas_day:
        raise WeatherDemandInputError("weather feature gas day does not match the target gas day")
    if feature.feature_policy.region != model.region:
        raise WeatherDemandInputError("weather feature region does not match the fitted model")
    if feature.feature_policy.gas_day_calendar != model.gas_day_calendar:
        raise WeatherDemandInputError("weather feature calendar does not match the fitted model")
    if feature.feature_policy_hash != model.feature_policy_hash:
        raise WeatherDemandInputError(
            "weather feature policy fingerprint does not match the fitted model"
        )
    if feature.input_type is not TemperatureInputType.FORECAST_VINTAGE:
        raise WeatherDemandInputError(
            "forward weather prediction requires a forecast vintage; realized weather "
            "cannot masquerade as a forecast"
        )
    vintage = feature.forecast_vintage
    if vintage is None:
        raise WeatherDemandInputError("forward weather prediction requires a forecast vintage")
    if feature.available_at > request.prediction_origin:
        raise WeatherDemandInputError("weather feature was not available at the prediction origin")
    if feature.prediction_origin > request.prediction_origin:
        raise WeatherDemandInputError(
            "weather feature prediction origin is after the requested prediction origin"
        )
    if vintage.issued_at > request.prediction_origin:
        raise WeatherDemandInputError(
            "weather forecast issue time is after the requested prediction origin"
        )
    return vintage


def _validate_weather_model_shape(model: FittedDemandModel) -> None:
    """Refuse a malformed frozen weather model before applying any coefficient."""

    if model.kind is not ModelKind.WEATHER_CALENDAR_RIDGE:
        raise WeatherDemandInputError("selected model is not a weather-calendar ridge model")
    if len(model.feature_names) <= len(_CALENDAR_FEATURE_NAMES):
        raise WeatherDemandInputError("fitted weather model has no weather feature columns")
    if model.feature_names[: len(_CALENDAR_FEATURE_NAMES)] != _CALENDAR_FEATURE_NAMES:
        raise WeatherDemandInputError("fitted weather model calendar feature names are unsupported")
    lengths = {
        len(model.feature_names),
        len(model.feature_means),
        len(model.feature_scales),
        len(model.coefficients),
    }
    if len(lengths) != 1:
        raise WeatherDemandInputError("fitted weather model arrays have inconsistent lengths")
    if not math.isfinite(model.intercept):
        raise WeatherDemandInputError("fitted weather model intercept is not finite")
    if any(not math.isfinite(value) for value in model.feature_means):
        raise WeatherDemandInputError("fitted weather model means are not finite")
    if any(not math.isfinite(value) or value <= 0.0 for value in model.feature_scales):
        raise WeatherDemandInputError("fitted weather model scales are not finite and positive")
    if any(not math.isfinite(value) for value in model.coefficients):
        raise WeatherDemandInputError("fitted weather model coefficients are not finite")


def _validate_baseline_model_shape(model: FittedDemandModel) -> None:
    """Refuse a malformed frozen baseline before returning a month mean."""

    if model.kind is not ModelKind.CALENDAR_BASELINE:
        raise WeatherDemandInputError("model is not a calendar baseline")
    if not math.isfinite(model.overall_mean):
        raise WeatherDemandInputError("fitted baseline overall mean is not finite")
    if any(not math.isfinite(value) for _, value in model.month_means):
        raise WeatherDemandInputError("fitted baseline month means are not finite")


def _prediction_row(
    model: FittedDemandModel, gas_day: date, feature: DailyWeatherFeature
) -> tuple[tuple[float, ...], tuple[PredictionFeatureRef, ...]]:
    """Build the candidate row from the frozen feature names and scalers."""

    values = list(_calendar_values(gas_day))
    refs: list[PredictionFeatureRef] = []
    for name in model.feature_names[len(_CALENDAR_FEATURE_NAMES) :]:
        weather_feature = _WEATHER_COLUMN_TO_FEATURE.get(name)
        if weather_feature is None:
            raise WeatherDemandInputError(
                f"fitted weather model contains unsupported feature name {name!r}"
            )
        value = feature.value_for(weather_feature)
        if value is None:
            raise MissingWeatherFeatureError(
                f"weather model requires {weather_feature.value}, but the feature row is missing it"
            )
        values.append(value)
        refs.append(PredictionFeatureRef(name=name, value=value))
    return tuple(values), tuple(refs)


def _finite_prediction(value: float) -> float:
    """Refuse non-finite or negative native-unit estimates without clamping."""

    resolved = float(value)
    if not math.isfinite(resolved):
        raise WeatherDemandInputError("prediction value must be finite")
    if resolved < 0.0:
        raise NegativeDemandEstimateError(
            "prediction is negative in the native demand unit; refusing to clamp it"
        )
    return resolved


def _prediction_interval(
    result: DemandModelResult,
    model: FittedDemandModel,
    value: float,
) -> tuple[DemandPredictionInterval | None, str | None]:
    """Use only stored, supported held-out residual evidence for an interval."""

    if model.kind is not ModelKind.WEATHER_CALENDAR_RIDGE:
        return None, "BASELINE_MODEL_HAS_NO_HELDOUT_RESIDUAL_INTERVAL"
    uncertainty = result.uncertainty
    if uncertainty is None:
        return None, result.uncertainty_reason or "NO_HELDOUT_RESIDUAL_INTERVAL"
    if result.validation_basis is ValidationBasis.SYNTHETIC_NOT_REAL:
        raise WeatherPredictionInputError(
            "synthetic validation evidence cannot support a prediction interval"
        )
    if uncertainty.method_version != RESIDUAL_INTERVAL_METHOD_VERSION:
        raise WeatherPredictionInputError("unsupported held-out residual interval method")
    if uncertainty.residual_count < 1 or uncertainty.residual_count > result.residual_count:
        raise WeatherPredictionInputError(
            "held-out residual count does not support the stored interval"
        )
    lower = value + uncertainty.lower_offset
    upper = value + uncertainty.upper_offset
    if not math.isfinite(lower) or not math.isfinite(upper) or lower > upper:
        raise WeatherPredictionInputError("held-out residual interval is not finite and ordered")
    return (
        DemandPredictionInterval(
            lower=lower,
            upper=upper,
            level=uncertainty.level,
            residual_count=uncertainty.residual_count,
            method_version=uncertainty.method_version,
        ),
        None,
    )


def predict_selected_demand(
    result: DemandModelResult, request: DemandPredictionRequest
) -> DemandPrediction:
    """Predict from the selected frozen model for an explicit future target.

    Selection and interval evidence are available only at ``validation_as_of``.
    A weather model consumes exactly one already-available forecast feature row
    and never refits, consults targets or uses a realized observation as a
    forward forecast. A selected calendar baseline refuses weather input and
    returns an explicitly labelled baseline reference.
    """

    if not isinstance(request, DemandPredictionRequest):
        raise TypeError("request must be a DemandPredictionRequest")
    evidence = _require_selection_evidence(result, request.prediction_origin)
    model = result.selected_model
    _validate_prediction_target(model, request)

    if model.kind is ModelKind.WEATHER_CALENDAR_RIDGE:
        feature = request.weather_feature
        if feature is None:
            raise MissingWeatherFeatureError(
                "weather model prediction requires one DailyWeatherFeature"
            )
        vintage = _validate_forecast_feature(model, request, feature)
        _validate_weather_model_shape(model)
        row, refs = _prediction_row(model, request.gas_day, feature)
        value = _finite_prediction(_predict_candidate(model, row))
        interval, interval_reason = _prediction_interval(result, model, value)
        return DemandPrediction(
            gas_day=request.gas_day,
            prediction_origin=request.prediction_origin,
            target_scope=request.target_scope,
            region=request.region,
            target_unit=request.target_unit,
            gas_day_calendar=request.gas_day_calendar,
            model_kind=model.kind,
            model_version=model.model_version,
            method_version=model.method_version,
            prediction_label="MODEL_OUTPUT",
            use_status=model.use_status,
            value=value,
            model_hash=model.model_hash,
            selection_hash=evidence.selection_hash,
            selection_as_of=evidence.validation_as_of,
            feature_policy_hash=model.feature_policy_hash,
            feature_refs=refs,
            weather_source_ref=feature.source_ref,
            weather_available_at=feature.available_at,
            forecast_vintage=vintage,
            interval=interval,
            interval_reason=interval_reason,
            target_label_basis=model.target_label_basis,
            target_label_policy_hash=model.target_label_policy_hash,
        )

    if model.kind is ModelKind.CALENDAR_BASELINE:
        if request.weather_feature is not None:
            raise WeatherDemandInputError(
                "selected calendar baseline does not consume weather features; use "
                "predict_baseline_demand for an explicit baseline reference"
            )
        _validate_baseline_model_shape(model)
        value = _finite_prediction(_predict_baseline(model, request.gas_day))
        return DemandPrediction(
            gas_day=request.gas_day,
            prediction_origin=request.prediction_origin,
            target_scope=request.target_scope,
            region=request.region,
            target_unit=request.target_unit,
            gas_day_calendar=request.gas_day_calendar,
            model_kind=model.kind,
            model_version=model.model_version,
            method_version=model.method_version,
            prediction_label=ModelUseStatus.CALENDAR_BASELINE_REFERENCE.value,
            use_status=model.use_status,
            value=value,
            model_hash=model.model_hash,
            selection_hash=evidence.selection_hash,
            selection_as_of=evidence.validation_as_of,
            feature_policy_hash=model.feature_policy_hash,
            feature_refs=(),
            weather_source_ref=None,
            weather_available_at=None,
            forecast_vintage=None,
            interval=None,
            interval_reason="BASELINE_MODEL_HAS_NO_HELDOUT_RESIDUAL_INTERVAL",
            target_label_basis=model.target_label_basis,
            target_label_policy_hash=model.target_label_policy_hash,
        )

    raise WeatherDemandInputError("unsupported selected model kind")


def predict_baseline_demand(
    result: DemandModelResult, request: DemandPredictionRequest
) -> DemandPrediction:
    """Return an explicitly labelled calendar-baseline prediction.

    This path always uses the frozen baseline month means. It refuses weather
    input instead of pretending weather sensitivity, and it never applies a
    weather candidate's residual interval. Selection evidence is still required
    because the fitted result's selection status is unavailable before
    ``validation_as_of``.
    """

    if not isinstance(request, DemandPredictionRequest):
        raise TypeError("request must be a DemandPredictionRequest")
    evidence = _require_selection_evidence(result, request.prediction_origin)
    if request.weather_feature is not None:
        raise WeatherDemandInputError(
            "explicit baseline prediction does not consume weather features"
        )
    model = result.baseline_model
    _validate_prediction_target(model, request)
    _validate_baseline_model_shape(model)
    value = _finite_prediction(_predict_baseline(model, request.gas_day))
    return DemandPrediction(
        gas_day=request.gas_day,
        prediction_origin=request.prediction_origin,
        target_scope=request.target_scope,
        region=request.region,
        target_unit=request.target_unit,
        gas_day_calendar=request.gas_day_calendar,
        model_kind=model.kind,
        model_version=model.model_version,
        method_version=model.method_version,
        prediction_label=ModelUseStatus.CALENDAR_BASELINE_REFERENCE.value,
        use_status=ModelUseStatus.CALENDAR_BASELINE_REFERENCE,
        value=value,
        model_hash=model.model_hash,
        selection_hash=evidence.selection_hash,
        selection_as_of=evidence.validation_as_of,
        feature_policy_hash=model.feature_policy_hash,
        feature_refs=(),
        weather_source_ref=None,
        weather_available_at=None,
        forecast_vintage=None,
        interval=None,
        interval_reason="EXPLICIT_BASELINE_REFERENCE_HAS_NO_HELDOUT_RESIDUAL_INTERVAL",
        target_label_basis=model.target_label_basis,
        target_label_policy_hash=model.target_label_policy_hash,
    )
