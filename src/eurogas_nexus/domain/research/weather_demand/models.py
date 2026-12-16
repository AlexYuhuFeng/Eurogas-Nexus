"""Demand model policy, fitted models, selection evidence and prediction contracts."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime

from eurogas_nexus.domain.market.gas_day import (
    DEFAULT_GAS_DAY_CALENDAR,
)
from eurogas_nexus.domain.ontology.vocabulary import (
    TargetScope,
    TemperatureInputType,
    WeatherFeature,
)
from eurogas_nexus.domain.research.weather_demand._common import (
    MAX_DEGREE_DAY_VALUE,
    MAX_FEATURE_ROWS,
    MAX_FOLDS,
    MAX_TARGET_ROWS,
    DemandTargetLabelBasis,
    DemandTargetLabelBasisError,
    ModelKind,
    ModelSelectionStatus,
    ModelUseStatus,
    NegativeDemandEstimateError,
    PromotionStatus,
    RetrospectiveTargetLabelConsumptionError,
    ValidationBasis,
    WeatherDemandInputError,
    _canonical_hash,
    _integer,
    _number,
    _text,
    _utc,
    _validate_calendar,
)
from eurogas_nexus.domain.research.weather_demand.degree_days import (
    DailyWeatherFeature,
    DegreeDayFeaturePolicy,
    ForecastVintageRef,
)
from eurogas_nexus.domain.research.weather_demand.targets import (
    DemandTargetLabelEvidence,
    DemandTargetLabelFact,
    _target_label_evidence_payload,
    _target_label_fact_payload,
    _target_label_policy_hash_for_basis,
)


@dataclass(frozen=True)
class DemandModelPolicy:
    """Frozen fitting cutoff, ridge penalty, selection rule and work bounds."""

    target_scope: TargetScope
    region: str
    target_unit: str
    gas_day_calendar: str
    training_cutoff: datetime
    validation_as_of: datetime
    ridge_lambda: float
    model_version: str
    validation_basis: ValidationBasis
    weather_features: tuple[WeatherFeature, ...]
    expected_feature_policy: DegreeDayFeaturePolicy
    min_training_rows: int
    min_validation_folds: int
    min_validation_predictions: int
    min_oos_coverage: float
    min_relative_mae_improvement: float
    min_fold_win_fraction: float
    min_residuals_for_interval: int
    interval_level: float = 0.8
    max_training_rows: int = 10_000
    max_features: int = 32
    max_folds: int = 31
    target_label_basis: DemandTargetLabelBasis = DemandTargetLabelBasis.ACTUAL_RECEIPT

    def __post_init__(self) -> None:
        object.__setattr__(self, "target_scope", TargetScope(self.target_scope))
        object.__setattr__(self, "region", _text(self.region, "region"))
        object.__setattr__(self, "target_unit", _text(self.target_unit, "target_unit").upper())
        object.__setattr__(self, "gas_day_calendar", _validate_calendar(self.gas_day_calendar))
        cutoff = _utc(self.training_cutoff, "training_cutoff")
        validation_as_of = _utc(self.validation_as_of, "validation_as_of")
        if validation_as_of < cutoff:
            raise WeatherDemandInputError("validation_as_of cannot precede training_cutoff")
        object.__setattr__(self, "training_cutoff", cutoff)
        object.__setattr__(self, "validation_as_of", validation_as_of)
        object.__setattr__(
            self,
            "ridge_lambda",
            _number(self.ridge_lambda, "ridge_lambda", minimum=1e-12, maximum=1e6),
        )
        object.__setattr__(self, "model_version", _text(self.model_version, "model_version"))
        object.__setattr__(self, "validation_basis", ValidationBasis(self.validation_basis))
        try:
            label_basis = DemandTargetLabelBasis(self.target_label_basis)
        except (TypeError, ValueError) as exc:
            raise DemandTargetLabelBasisError("unsupported demand target label basis") from exc
        if (
            label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT
            and self.validation_basis is ValidationBasis.GENUINE_FORECAST_VINTAGE_OOS
        ):
            raise DemandTargetLabelBasisError(
                "retrospective target labels cannot claim genuine forecast-vintage OOS"
            )
        object.__setattr__(self, "target_label_basis", label_basis)
        features = tuple(WeatherFeature(feature) for feature in self.weather_features)
        if not features:
            raise WeatherDemandInputError("at least one weather feature is required")
        if len(set(features)) != len(features):
            raise WeatherDemandInputError("weather_features contains duplicates")
        object.__setattr__(self, "weather_features", features)
        if not isinstance(self.expected_feature_policy, DegreeDayFeaturePolicy):
            raise WeatherDemandInputError(
                "expected_feature_policy must be a DegreeDayFeaturePolicy"
            )
        if self.expected_feature_policy.region != self.region:
            raise WeatherDemandInputError(
                "expected feature policy region must match the model region"
            )
        if self.expected_feature_policy.gas_day_calendar != self.gas_day_calendar:
            raise WeatherDemandInputError(
                "expected feature policy calendar must match the model calendar"
            )
        object.__setattr__(
            self,
            "min_training_rows",
            _integer(
                self.min_training_rows, "min_training_rows", minimum=1, maximum=MAX_FEATURE_ROWS
            ),
        )
        object.__setattr__(
            self,
            "max_training_rows",
            _integer(
                self.max_training_rows, "max_training_rows", minimum=1, maximum=MAX_TARGET_ROWS
            ),
        )
        if self.min_training_rows > self.max_training_rows:
            raise WeatherDemandInputError("min_training_rows exceeds max_training_rows")
        object.__setattr__(
            self,
            "min_validation_folds",
            _integer(
                self.min_validation_folds, "min_validation_folds", minimum=1, maximum=MAX_FOLDS
            ),
        )
        object.__setattr__(
            self,
            "max_folds",
            _integer(self.max_folds, "max_folds", minimum=1, maximum=MAX_FOLDS),
        )
        if self.min_validation_folds > self.max_folds:
            raise WeatherDemandInputError("min_validation_folds exceeds max_folds")
        object.__setattr__(
            self,
            "min_validation_predictions",
            _integer(
                self.min_validation_predictions,
                "min_validation_predictions",
                minimum=1,
                maximum=MAX_FOLDS,
            ),
        )
        for name in (
            "min_oos_coverage",
            "min_relative_mae_improvement",
            "min_fold_win_fraction",
            "interval_level",
        ):
            value = _number(getattr(self, name), name, minimum=0.0, maximum=1.0)
            if name == "interval_level" and not 0.0 < value < 1.0:
                raise WeatherDemandInputError("interval_level must be strictly inside (0, 1)")
            object.__setattr__(self, name, value)
        object.__setattr__(
            self,
            "min_residuals_for_interval",
            _integer(
                self.min_residuals_for_interval,
                "min_residuals_for_interval",
                minimum=0,
                maximum=MAX_FOLDS,
            ),
        )
        object.__setattr__(
            self,
            "max_features",
            _integer(self.max_features, "max_features", minimum=1, maximum=256),
        )
        if _feature_count(self) > self.max_features:
            raise WeatherDemandInputError("selected features exceed max_features")

    @property
    def target_label_policy_hash(self) -> str:
        """Return the stable identity of the explicit target-label basis/method."""

        return _target_label_policy_hash_for_basis(self.target_label_basis)


@dataclass(frozen=True)
class ModelMetrics:
    """MAE, RMSE and bias in the target's native unit; never a percentage claim."""

    mae: float
    rmse: float
    bias: float
    count: int


@dataclass(frozen=True)
class DemandFoldResult:
    """One daily expanding-window fold with actual and model predictions separated."""

    fold_origin: datetime
    validation_gas_day: date
    training_rows: int
    actual_value: float
    baseline_prediction: float
    candidate_prediction: float
    input_type: TemperatureInputType
    training_target_facts: tuple[DemandTargetLabelFact, ...] = ()

    def __post_init__(self) -> None:
        facts = tuple(self.training_target_facts)
        if any(not isinstance(fact, DemandTargetLabelFact) for fact in facts):
            raise DemandTargetLabelBasisError("unsupported fold training target fact type")
        object.__setattr__(self, "training_target_facts", facts)


@dataclass(frozen=True)
class ResidualUncertainty:
    """Empirical held-out residual interval; offsets apply to a model prediction."""

    level: float
    lower_offset: float
    upper_offset: float
    residual_count: int
    method_version: str


def _validate_model_target_label_facts(
    *,
    basis: DemandTargetLabelBasis,
    target_scope: TargetScope,
    region: str,
    target_unit: str,
    training_cutoff: datetime,
    training_rows: int,
    target_revision_ids: tuple[str, ...],
    facts: tuple[DemandTargetLabelFact, ...],
) -> None:
    """Refuse model label facts that do not exactly bind the frozen model.

    Fact membership in a wider analysis-as-of evidence set is necessary but not
    sufficient: the model needs exactly one complete fact per training row, the
    same revision identities, the same target identity, and no label clock after
    its frozen training cutoff. This never widens an earlier fold with revisions
    that only became eligible later.
    """

    if len(facts) != training_rows:
        raise DemandTargetLabelBasisError(
            "fitted-model training label facts count does not match training_rows"
        )
    if len(set(facts)) != len(facts):
        raise DemandTargetLabelBasisError(
            "duplicate fitted-model training label facts are not allowed"
        )
    if any(fact.label_basis is not basis for fact in facts):
        raise DemandTargetLabelBasisError("fitted-model label facts mix label bases")
    if any(
        fact.scope != target_scope
        or fact.region != region
        or fact.unit != target_unit
        for fact in facts
    ):
        raise DemandTargetLabelBasisError(
            "fitted-model training label fact target identity differs from the model"
        )
    if any(fact.label_at > training_cutoff for fact in facts):
        raise DemandTargetLabelBasisError(
            "fitted-model training label clock follows the model training cutoff"
        )
    fact_revision_ids = tuple(sorted({fact.revision_id for fact in facts}))
    if fact_revision_ids != tuple(target_revision_ids):
        raise DemandTargetLabelBasisError(
            "fitted-model training label revision ids do not match target_revision_ids"
        )


@dataclass(frozen=True)
class FittedDemandModel:
    """A frozen fitted model; this module never marks one production-promoted."""

    kind: ModelKind
    model_version: str
    method_version: str
    target_scope: TargetScope
    region: str
    target_unit: str
    gas_day_calendar: str
    feature_policy_hash: str
    training_cutoff: datetime
    feature_names: tuple[str, ...]
    feature_means: tuple[float, ...]
    feature_scales: tuple[float, ...]
    coefficients: tuple[float, ...]
    intercept: float
    month_means: tuple[tuple[int, float], ...]
    overall_mean: float
    ridge_lambda: float | None
    calendar_method: str
    training_rows: int
    source_refs: tuple[str, ...]
    target_revision_ids: tuple[str, ...]
    weather_vintage_ids: tuple[str, ...]
    validation_basis: ValidationBasis
    use_status: ModelUseStatus
    model_hash: str
    target_label_basis: DemandTargetLabelBasis = DemandTargetLabelBasis.ACTUAL_RECEIPT
    target_label_policy_hash: str | None = None
    target_label_facts: tuple[DemandTargetLabelFact, ...] = ()

    def __post_init__(self) -> None:
        try:
            basis = DemandTargetLabelBasis(self.target_label_basis)
        except (TypeError, ValueError) as exc:
            raise DemandTargetLabelBasisError("unsupported fitted-model label basis") from exc
        object.__setattr__(self, "target_label_basis", basis)
        facts = tuple(self.target_label_facts)
        if any(not isinstance(fact, DemandTargetLabelFact) for fact in facts):
            raise DemandTargetLabelBasisError("unsupported fitted-model label fact type")
        if basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
            if self.target_label_policy_hash is not None:
                raise DemandTargetLabelBasisError(
                    "actual-receipt model cannot carry a retrospective label policy hash"
                )
            if facts:
                raise DemandTargetLabelBasisError(
                    "actual-receipt model cannot carry retrospective label facts"
                )
            return
        if self.target_label_policy_hash is None:
            raise DemandTargetLabelBasisError(
                "retrospective model requires its target label policy hash"
            )
        object.__setattr__(
            self,
            "target_label_policy_hash",
            _text(self.target_label_policy_hash, "target_label_policy_hash"),
        )
        if self.target_label_policy_hash != _target_label_policy_hash_for_basis(basis):
            raise DemandTargetLabelBasisError(
                "fitted-model label policy hash does not match its explicit basis and method"
            )
        if not facts:
            raise DemandTargetLabelBasisError(
                "retrospective fitted model requires complete training label facts"
            )
        if any(fact.label_basis is not basis for fact in facts):
            raise DemandTargetLabelBasisError("fitted-model label facts mix label bases")
        ordered_facts = tuple(
            sorted(
                facts,
                key=lambda fact: (fact.gas_day, fact.revision, fact.revision_id),
            )
        )
        _validate_model_target_label_facts(
            basis=basis,
            target_scope=self.target_scope,
            region=self.region,
            target_unit=self.target_unit,
            training_cutoff=self.training_cutoff,
            training_rows=self.training_rows,
            target_revision_ids=tuple(self.target_revision_ids),
            facts=ordered_facts,
        )
        object.__setattr__(self, "target_label_facts", ordered_facts)


def _fold_payload(fold: DemandFoldResult) -> dict[str, object]:
    """Return the complete deterministic identity a fold currently records.

    Default folds bind origin/day/values and input type only. Nondefault folds
    additionally bind the complete target-revision, receipt and effective-clock
    facts used for training. This is identity evidence, not a raw-data proof.
    """

    payload: dict[str, object] = {
        "fold_origin": fold.fold_origin.isoformat(),
        "validation_gas_day": fold.validation_gas_day.isoformat(),
        "training_rows": fold.training_rows,
        "actual_value": fold.actual_value,
        "baseline_prediction": fold.baseline_prediction,
        "candidate_prediction": fold.candidate_prediction,
        "input_type": fold.input_type.value,
    }
    if fold.training_target_facts:
        payload["training_target_facts"] = [
            _target_label_fact_payload(fact) for fact in fold.training_target_facts
        ]
    return payload


def _uncertainty_payload(
    uncertainty: ResidualUncertainty | None,
) -> dict[str, object] | None:
    """Return a deterministic JSON-safe identity for optional interval evidence."""

    if uncertainty is None:
        return None
    return {
        "level": uncertainty.level,
        "lower_offset": uncertainty.lower_offset,
        "upper_offset": uncertainty.upper_offset,
        "residual_count": uncertainty.residual_count,
        "method_version": uncertainty.method_version,
    }


def _fold_win_fraction(folds: tuple[DemandFoldResult, ...]) -> float:
    """Return the deterministic fraction of folds where the candidate won."""

    if not folds:
        return 0.0
    wins = sum(
        1
        for fold in folds
        if abs(fold.candidate_prediction - fold.actual_value)
        < abs(fold.baseline_prediction - fold.actual_value)
    )
    return wins / len(folds)


@dataclass(frozen=True)
class DemandSelectionEvidence:
    """Frozen selection evidence whose availability starts at ``validation_as_of``.

    The hash deterministically binds the selected/baseline/candidate model hashes,
    every measured fold currently retained, the uncertainty payload and reason,
    validation basis, selection status/reason, metrics, counts and policy
    thresholds. Nondefault runs additionally bind complete target label evidence
    and per-fold training facts. It contains no wall-clock execution time. This is
    integrity consistency, not a cryptographic signature or raw-data proof.
    """

    validation_as_of: datetime
    selected_model_hash: str
    baseline_model_hash: str
    candidate_model_hash: str | None
    selection_status: ModelSelectionStatus
    selection_reason: str
    validation_basis: ValidationBasis
    baseline_oos: ModelMetrics | None
    candidate_oos: ModelMetrics | None
    fold_count: int
    fold_win_fraction: float
    oos_coverage: float
    residual_count: int
    policy_thresholds: tuple[tuple[str, float], ...]
    folds: tuple[DemandFoldResult, ...] = ()
    uncertainty: ResidualUncertainty | None = None
    uncertainty_reason: str | None = None
    target_label_evidence: DemandTargetLabelEvidence | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "validation_as_of", _utc(self.validation_as_of, "validation_as_of")
        )
        for name in ("selected_model_hash", "baseline_model_hash"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.candidate_model_hash is not None:
            object.__setattr__(
                self,
                "candidate_model_hash",
                _text(self.candidate_model_hash, "candidate_model_hash"),
            )
        object.__setattr__(
            self,
            "selection_status",
            ModelSelectionStatus(self.selection_status),
        )
        object.__setattr__(
            self,
            "selection_reason",
            _text(self.selection_reason, "selection_reason"),
        )
        object.__setattr__(
            self,
            "validation_basis",
            ValidationBasis(self.validation_basis),
        )
        object.__setattr__(
            self,
            "fold_count",
            _integer(self.fold_count, "fold_count", minimum=0, maximum=1_000_000),
        )
        object.__setattr__(
            self,
            "fold_win_fraction",
            _number(
                self.fold_win_fraction,
                "fold_win_fraction",
                minimum=0.0,
                maximum=1.0,
            ),
        )
        object.__setattr__(
            self,
            "oos_coverage",
            _number(self.oos_coverage, "oos_coverage", minimum=0.0, maximum=1.0),
        )
        object.__setattr__(
            self,
            "residual_count",
            _integer(
                self.residual_count,
                "residual_count",
                minimum=0,
                maximum=1_000_000,
            ),
        )
        thresholds = tuple(
            (
                _text(name, "policy_threshold name"),
                _number(value, name, minimum=-1e12, maximum=1e12),
            )
            for name, value in self.policy_thresholds
        )
        object.__setattr__(self, "policy_thresholds", thresholds)
        folds = tuple(self.folds)
        if any(not isinstance(fold, DemandFoldResult) for fold in folds):
            raise WeatherDemandInputError(
                "selection evidence folds must contain DemandFoldResult values"
            )
        object.__setattr__(self, "folds", folds)
        label_evidence = self.target_label_evidence
        if label_evidence is not None and not isinstance(
            label_evidence, DemandTargetLabelEvidence
        ):
            raise DemandTargetLabelBasisError("unsupported target label evidence type")
        if label_evidence is None:
            if any(fold.training_target_facts for fold in folds):
                raise DemandTargetLabelBasisError(
                    "default selection evidence cannot carry retrospective fold label facts"
                )
        elif label_evidence.analysis_as_of != self.validation_as_of:
            raise DemandTargetLabelBasisError(
                "target label evidence analysis cutoff differs from selection validation_as_of"
            )
        if self.uncertainty is not None and not isinstance(
            self.uncertainty, ResidualUncertainty
        ):
            raise WeatherDemandInputError(
                "selection evidence uncertainty must be a ResidualUncertainty or None"
            )
        if self.uncertainty_reason is not None:
            object.__setattr__(
                self,
                "uncertainty_reason",
                _text(self.uncertainty_reason, "uncertainty_reason"),
            )

    @property
    def target_label_basis(self) -> DemandTargetLabelBasis:
        """Return the evidence-carried label basis, defaulting only when absent."""

        if self.target_label_evidence is None:
            return DemandTargetLabelBasis.ACTUAL_RECEIPT
        return self.target_label_evidence.basis

    @property
    def target_label_policy_hash(self) -> str | None:
        """Return the nondefault label policy hash when complete evidence exists."""

        if self.target_label_evidence is None:
            return None
        return self.target_label_evidence.policy_hash

    @property
    def selection_hash(self) -> str:
        """Return the deterministic selection-evidence fingerprint."""

        payload: dict[str, object] = {
            "schema": "demand-selection-evidence/v2",
            "validation_as_of": self.validation_as_of.isoformat(),
            "selected_model_hash": self.selected_model_hash,
            "baseline_model_hash": self.baseline_model_hash,
            "candidate_model_hash": self.candidate_model_hash,
            "selection_status": self.selection_status.value,
            "selection_reason": self.selection_reason,
            "validation_basis": self.validation_basis.value,
            "baseline_oos": _metrics_payload(self.baseline_oos),
            "candidate_oos": _metrics_payload(self.candidate_oos),
            "fold_count": self.fold_count,
            "folds": [_fold_payload(fold) for fold in self.folds],
            "fold_win_fraction": self.fold_win_fraction,
            "oos_coverage": self.oos_coverage,
            "residual_count": self.residual_count,
            "uncertainty": _uncertainty_payload(self.uncertainty),
            "uncertainty_reason": self.uncertainty_reason,
            "policy_thresholds": sorted(
                [[name, value] for name, value in self.policy_thresholds]
            ),
        }
        if self.target_label_evidence is not None:
            payload["target_label_evidence"] = _target_label_evidence_payload(
                self.target_label_evidence
            )
        return _canonical_hash(payload)


@dataclass(frozen=True)
class DemandModelResult:
    """Baseline, optional weather candidate and measured OOS selection outcome."""

    baseline_model: FittedDemandModel
    candidate_model: FittedDemandModel | None
    selected_model: FittedDemandModel
    selection_status: ModelSelectionStatus
    selection_reason: str
    validation_basis: ValidationBasis
    folds: tuple[DemandFoldResult, ...]
    baseline_oos: ModelMetrics | None
    candidate_oos: ModelMetrics | None
    oos_coverage: float
    residual_count: int
    uncertainty: ResidualUncertainty | None
    uncertainty_reason: str | None
    production_promotion: PromotionStatus
    prediction_label: str = "MODEL_OUTPUT"
    selection_evidence: DemandSelectionEvidence | None = None

    @property
    def selection_as_of(self) -> datetime | None:
        """Return the validation cutoff that makes selection evidence available."""

        if self.selection_evidence is None:
            return None
        return self.selection_evidence.validation_as_of

    @property
    def validation_as_of(self) -> datetime | None:
        """Alias for the selection-evidence availability cutoff."""

        return self.selection_as_of

    @property
    def selection_hash(self) -> str | None:
        """Return the deterministic selection-evidence hash when present."""

        if self.selection_evidence is None:
            return None
        return self.selection_evidence.selection_hash

    @property
    def target_label_evidence(self) -> DemandTargetLabelEvidence | None:
        """Return complete nondefault target-label evidence when present."""

        if self.selection_evidence is None:
            return None
        return self.selection_evidence.target_label_evidence

    @property
    def target_label_basis(self) -> DemandTargetLabelBasis:
        """Return the basis self-described by evidence, or the selected model."""

        evidence = self.target_label_evidence
        if evidence is not None:
            return evidence.basis
        return self.selected_model.target_label_basis

    @property
    def target_label_policy_hash(self) -> str | None:
        """Return the nondefault label policy hash, if this result carries one."""

        evidence = self.target_label_evidence
        if evidence is not None:
            return evidence.policy_hash
        return self.selected_model.target_label_policy_hash

    @property
    def retrospective_target_labels(self) -> bool:
        """Whether this result carries the explicit reconstructed research basis."""

        return self.target_label_basis is not DemandTargetLabelBasis.ACTUAL_RECEIPT


@dataclass(frozen=True)
class PredictionFeatureRef:
    """One frozen weather column actually consumed by a prediction."""

    name: str
    value: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _text(self.name, "feature name"))
        object.__setattr__(
            self,
            "value",
            _number(self.value, "feature value", minimum=0.0, maximum=MAX_DEGREE_DAY_VALUE),
        )


@dataclass(frozen=True)
class DemandPredictionRequest:
    """Explicit target, prediction origin and optional forward weather candidate."""

    gas_day: date
    prediction_origin: datetime
    target_scope: TargetScope
    region: str
    target_unit: str
    gas_day_calendar: str = DEFAULT_GAS_DAY_CALENDAR
    weather_feature: DailyWeatherFeature | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.gas_day, date) or isinstance(self.gas_day, datetime):
            raise WeatherDemandInputError("gas_day must be a date")
        if not date(2000, 1, 1) <= self.gas_day <= date(2100, 12, 31):
            raise WeatherDemandInputError("gas_day is outside the supported range")
        object.__setattr__(
            self, "prediction_origin", _utc(self.prediction_origin, "prediction_origin")
        )
        object.__setattr__(self, "target_scope", TargetScope(self.target_scope))
        object.__setattr__(self, "region", _text(self.region, "region"))
        object.__setattr__(self, "target_unit", _text(self.target_unit, "target_unit").upper())
        object.__setattr__(self, "gas_day_calendar", _validate_calendar(self.gas_day_calendar))
        if self.weather_feature is not None and not isinstance(
            self.weather_feature, DailyWeatherFeature
        ):
            raise WeatherDemandInputError("weather_feature must be a DailyWeatherFeature or None")


@dataclass(frozen=True)
class DemandPredictionInterval:
    """Empirical held-out residual interval, never a coverage guarantee."""

    lower: float
    upper: float
    level: float
    residual_count: int
    method_version: str
    label: str = "EMPIRICAL_HELDOUT_RESIDUAL_RESEARCH_INTERVAL"
    coverage_guarantee: bool = False
    production_promotion: PromotionStatus = PromotionStatus.NOT_PROMOTED

    def __post_init__(self) -> None:
        lower = _number(self.lower, "interval lower", minimum=-1e30, maximum=1e30)
        upper = _number(self.upper, "interval upper", minimum=-1e30, maximum=1e30)
        if lower > upper:
            raise WeatherDemandInputError("interval lower cannot exceed interval upper")
        level = _number(self.level, "interval level", minimum=0.0, maximum=1.0)
        if not 0.0 < level < 1.0:
            raise WeatherDemandInputError("interval level must be strictly inside (0, 1)")
        object.__setattr__(self, "lower", lower)
        object.__setattr__(self, "upper", upper)
        object.__setattr__(self, "level", level)
        object.__setattr__(
            self,
            "residual_count",
            _integer(self.residual_count, "residual_count", minimum=1, maximum=1_000_000),
        )
        object.__setattr__(self, "method_version", _text(self.method_version, "method_version"))
        object.__setattr__(self, "label", _text(self.label, "label"))
        if self.coverage_guarantee:
            raise WeatherDemandInputError("empirical research intervals have no coverage guarantee")
        object.__setattr__(self, "coverage_guarantee", False)
        object.__setattr__(
            self, "production_promotion", PromotionStatus(self.production_promotion)
        )


@dataclass(frozen=True)
class DemandPrediction:
    """One pure native-unit prediction from an already fitted research result."""

    gas_day: date
    prediction_origin: datetime
    target_scope: TargetScope
    region: str
    target_unit: str
    gas_day_calendar: str
    model_kind: ModelKind
    model_version: str
    method_version: str
    prediction_label: str
    use_status: ModelUseStatus
    value: float
    model_hash: str
    selection_hash: str
    selection_as_of: datetime
    feature_policy_hash: str
    feature_refs: tuple[PredictionFeatureRef, ...]
    weather_source_ref: str | None
    weather_available_at: datetime | None
    forecast_vintage: ForecastVintageRef | None
    interval: DemandPredictionInterval | None
    interval_reason: str | None
    production_promotion: PromotionStatus = PromotionStatus.NOT_PROMOTED
    target_label_basis: DemandTargetLabelBasis = DemandTargetLabelBasis.ACTUAL_RECEIPT
    target_label_policy_hash: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.gas_day, date) or isinstance(self.gas_day, datetime):
            raise WeatherDemandInputError("gas_day must be a date")
        object.__setattr__(
            self, "prediction_origin", _utc(self.prediction_origin, "prediction_origin")
        )
        object.__setattr__(self, "selection_as_of", _utc(self.selection_as_of, "selection_as_of"))
        object.__setattr__(self, "target_scope", TargetScope(self.target_scope))
        object.__setattr__(self, "region", _text(self.region, "region"))
        object.__setattr__(self, "target_unit", _text(self.target_unit, "target_unit").upper())
        object.__setattr__(self, "gas_day_calendar", _validate_calendar(self.gas_day_calendar))
        object.__setattr__(self, "model_kind", ModelKind(self.model_kind))
        for name in (
            "model_version",
            "method_version",
            "prediction_label",
            "model_hash",
            "selection_hash",
            "feature_policy_hash",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "use_status", ModelUseStatus(self.use_status))
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise WeatherDemandInputError("prediction value must be numeric")
        value = float(self.value)
        if not math.isfinite(value):
            raise WeatherDemandInputError("prediction value must be finite")
        if value < 0.0:
            raise NegativeDemandEstimateError(
                "prediction is negative in the native demand unit; refusing to clamp it"
            )
        object.__setattr__(self, "value", value)
        refs = tuple(self.feature_refs)
        if any(not isinstance(ref, PredictionFeatureRef) for ref in refs):
            raise WeatherDemandInputError("feature_refs must contain PredictionFeatureRef values")
        object.__setattr__(self, "feature_refs", refs)
        if self.weather_source_ref is not None:
            object.__setattr__(
                self, "weather_source_ref", _text(self.weather_source_ref, "weather_source_ref")
            )
        if self.weather_available_at is not None:
            object.__setattr__(
                self,
                "weather_available_at",
                _utc(self.weather_available_at, "weather_available_at"),
            )
        if self.forecast_vintage is not None and not isinstance(
            self.forecast_vintage, ForecastVintageRef
        ):
            raise WeatherDemandInputError("forecast_vintage must be a ForecastVintageRef or None")
        if self.interval is not None and not isinstance(self.interval, DemandPredictionInterval):
            raise WeatherDemandInputError("interval must be a DemandPredictionInterval or None")
        if self.interval_reason is not None:
            object.__setattr__(
                self, "interval_reason", _text(self.interval_reason, "interval_reason")
            )
        object.__setattr__(
            self, "production_promotion", PromotionStatus(self.production_promotion)
        )
        try:
            label_basis = DemandTargetLabelBasis(self.target_label_basis)
        except (TypeError, ValueError) as exc:
            raise DemandTargetLabelBasisError("unsupported prediction label basis") from exc
        object.__setattr__(self, "target_label_basis", label_basis)
        if label_basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
            if self.target_label_policy_hash is not None:
                raise DemandTargetLabelBasisError(
                    "actual-receipt prediction cannot carry a retrospective label policy hash"
                )
        else:
            raise RetrospectiveTargetLabelConsumptionError(
                "retrospective provider-applicability target labels are research evidence "
                "only; direct prediction construction is refused until complete downstream "
                "label-evidence propagation is reviewed"
            )


def _feature_names(policy: DemandModelPolicy) -> tuple[str, ...]:
    """Return the explicit ordered candidate feature names."""

    names = ["calendar_sin_annual", "calendar_cos_annual"]
    names.extend(f"weekday_{day}" for day in ("tue", "wed", "thu", "fri", "sat", "sun"))
    names.extend(
        {
            WeatherFeature.HDD_MEAN: "weather_hdd_mean",
            WeatherFeature.CDD_MEAN: "weather_cdd_mean",
            WeatherFeature.HDD_INTEGRAL: "weather_hdd_integral",
            WeatherFeature.CDD_INTEGRAL: "weather_cdd_integral",
        }[feature]
        for feature in policy.weather_features
    )
    return tuple(names)


def _feature_count(policy: DemandModelPolicy) -> int:
    """Return the bounded candidate dimension without materializing a matrix."""

    return 8 + len(policy.weather_features)


def _metrics_payload(metrics: ModelMetrics | None) -> dict[str, object] | None:
    """Return a deterministic JSON-safe identity for optional measured metrics."""

    if metrics is None:
        return None
    return {
        "mae": metrics.mae,
        "rmse": metrics.rmse,
        "bias": metrics.bias,
        "count": metrics.count,
    }
