"""Point-in-time weather features and bounded regional gas-demand models.

This module is the pure-domain core between immutable ECMWF forecast vintages and
native-unit regional demand fitting. It deliberately contains no ingestion, API,
storage, scheduler or UI dependency.

The two halves are separate contracts:

* :func:`compute_degree_days` turns explicit, weighted location temperatures into
  named daily-mean HDD/CDD and true-time-integral degree-days. It freezes one
  available forecast vintage, never treats a forecast as an observation, and
  returns ``None`` rather than zero for insufficient coverage.
* :func:`fit_weather_demand_model` fits a calendar/seasonal baseline and a
  weather-plus-calendar ridge candidate on point-in-time rows, compares them on
  expanding daily out-of-sample folds, and returns a research model. Nothing here
  promotes a model, claims real accuracy, converts native units or builds a
  pan-European aggregate.

Demand fitting imports NumPy lazily and only when a candidate model is actually
fitted. NumPy remains a separately reviewed dependency: this module never installs
it, weakens its license gate or substitutes a hand-written solver. Degree-day
calculation itself is pure Python and does not import NumPy.

Physical calculations use binary floating point and are approximate. They are
not financial-exact arithmetic. Invalid, non-finite or implausibly bounded inputs
are refused before calculation.
"""

from __future__ import annotations

from eurogas_nexus.domain.ontology.vocabulary import (
    DemandTargetQuality,
    TargetScope,
    TemperatureDerivationMethod,
    TemperatureInputType,
    WeatherFeature,
)
from eurogas_nexus.domain.research.weather_demand._common import (
    BASELINE_METHOD_VERSION,
    CALENDAR_FEATURE_METHOD,
    DEGREE_DAY_METHOD_VERSION,
    DEGREE_DAY_OUTPUT_NAMES,
    DEMAND_MODEL_METHOD_VERSION,
    DEMAND_TARGET_LABEL_METHOD_VERSION,
    FINAL_TARGET_TRUTH_LABEL,
    MAX_DEGREE_BASE_C,
    MAX_DEGREE_DAY_VALUE,
    MAX_DEMAND_VALUE,
    MAX_FEATURE_ROWS,
    MAX_FOLDS,
    MAX_TARGET_ROWS,
    MAX_TEMPERATURE_C,
    MAX_TEMPERATURE_INTERVALS,
    MAX_WEATHER_DAYS,
    MIN_DEGREE_BASE_C,
    MIN_TEMPERATURE_C,
    RESIDUAL_INTERVAL_METHOD_VERSION,
    AmbiguousWeatherInputError,
    DemandTargetLabelBasis,
    DemandTargetLabelBasisError,
    MissingNumpyError,
    MissingWeatherFeatureError,
    ModelKind,
    ModelSelectionStatus,
    ModelUseStatus,
    NegativeDemandEstimateError,
    PromotionStatus,
    RetrospectiveTargetLabelConsumptionError,
    SelectionEvidenceUnavailableError,
    ValidationBasis,
    WeatherDemandInputError,
    WeatherPredictionInputError,
)
from eurogas_nexus.domain.research.weather_demand.degree_days import (
    DailyDegreeDay,
    DailyLocationCoverage,
    DailyWeatherFeature,
    DegreeDayFeaturePolicy,
    DegreeDayPolicy,
    DegreeDayRequest,
    DegreeDayResult,
    ForecastTemperatureInterval,
    ForecastVintageRef,
    RealizedTemperatureInterval,
    RegionLocationWeight,
    TemperatureInterval,
    compute_degree_days,
)
from eurogas_nexus.domain.research.weather_demand.fit import (
    TrainingRow,
    _resolve_targets,
    _resolve_targets_for_policy,
    fit_weather_demand_model,
)
from eurogas_nexus.domain.research.weather_demand.models import (
    DemandFoldResult,
    DemandModelPolicy,
    DemandModelResult,
    DemandPrediction,
    DemandPredictionInterval,
    DemandPredictionRequest,
    DemandSelectionEvidence,
    FittedDemandModel,
    ModelMetrics,
    PredictionFeatureRef,
    ResidualUncertainty,
)
from eurogas_nexus.domain.research.weather_demand.predict import (
    _assert_target_label_consistency,
    predict_baseline_demand,
    predict_selected_demand,
)
from eurogas_nexus.domain.research.weather_demand.targets import (
    DemandTargetLabelEvidence,
    DemandTargetLabelFact,
    DemandTargetRow,
    _target_label_policy_hash_for_basis,
)

__all__ = [
    "AmbiguousWeatherInputError",
    "BASELINE_METHOD_VERSION",
    "CALENDAR_FEATURE_METHOD",
    "DEGREE_DAY_METHOD_VERSION",
    "DEGREE_DAY_OUTPUT_NAMES",
    "DEMAND_MODEL_METHOD_VERSION",
    "DEMAND_TARGET_LABEL_METHOD_VERSION",
    "DailyDegreeDay",
    "DailyLocationCoverage",
    "DailyWeatherFeature",
    "DegreeDayFeaturePolicy",
    "DegreeDayPolicy",
    "DegreeDayRequest",
    "DegreeDayResult",
    "DemandFoldResult",
    "DemandModelPolicy",
    "DemandModelResult",
    "DemandPrediction",
    "DemandPredictionInterval",
    "DemandPredictionRequest",
    "DemandSelectionEvidence",
    "DemandTargetLabelBasis",
    "DemandTargetLabelBasisError",
    "DemandTargetLabelEvidence",
    "DemandTargetLabelFact",
    "DemandTargetQuality",
    "DemandTargetRow",
    "FINAL_TARGET_TRUTH_LABEL",
    "FittedDemandModel",
    "ForecastTemperatureInterval",
    "ForecastVintageRef",
    "MAX_DEGREE_BASE_C",
    "MAX_DEGREE_DAY_VALUE",
    "MAX_DEMAND_VALUE",
    "MAX_FEATURE_ROWS",
    "MAX_FOLDS",
    "MAX_TARGET_ROWS",
    "MAX_TEMPERATURE_C",
    "MAX_TEMPERATURE_INTERVALS",
    "MAX_WEATHER_DAYS",
    "MIN_DEGREE_BASE_C",
    "MIN_TEMPERATURE_C",
    "MissingNumpyError",
    "MissingWeatherFeatureError",
    "ModelKind",
    "ModelMetrics",
    "ModelSelectionStatus",
    "ModelUseStatus",
    "NegativeDemandEstimateError",
    "PredictionFeatureRef",
    "PromotionStatus",
    "RESIDUAL_INTERVAL_METHOD_VERSION",
    "RealizedTemperatureInterval",
    "RegionLocationWeight",
    "ResidualUncertainty",
    "RetrospectiveTargetLabelConsumptionError",
    "SelectionEvidenceUnavailableError",
    "TargetScope",
    "TemperatureDerivationMethod",
    "TemperatureInputType",
    "TemperatureInterval",
    "TrainingRow",
    "ValidationBasis",
    "WeatherDemandInputError",
    "WeatherFeature",
    "WeatherPredictionInputError",
    "_assert_target_label_consistency",
    "_resolve_targets",
    "_resolve_targets_for_policy",
    "_target_label_policy_hash_for_basis",
    "compute_degree_days",
    "fit_weather_demand_model",
    "predict_baseline_demand",
    "predict_selected_demand",
]
