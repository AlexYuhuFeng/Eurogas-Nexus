"""Shared errors, enums, bounds and validation helpers of the weather-demand core."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, date, datetime
from enum import StrEnum

from eurogas_nexus.domain.market.gas_day import (
    gas_day_start_for_date,
)

DEGREE_DAY_METHOD_VERSION = "degree-day-mean-and-integral/v1"


DEMAND_MODEL_METHOD_VERSION = "weather-calendar-ridge/v1"


CALENDAR_FEATURE_METHOD = "annual-harmonic-1-weekday-monday-reference/v1"


BASELINE_METHOD_VERSION = "calendar-month-mean/v1"


RESIDUAL_INTERVAL_METHOD_VERSION = "empirical-heldout-residual-central/v1"


DEGREE_DAY_OUTPUT_NAMES = (
    "DAILY_MEAN_HDD",
    "DAILY_MEAN_CDD",
    "TIME_INTEGRAL_HEATING_DEGREE_DAY",
    "TIME_INTEGRAL_COOLING_DEGREE_DAY",
)


MAX_WEATHER_DAYS = 366


MAX_TEMPERATURE_INTERVALS = 100_000


MAX_TARGET_ROWS = 100_000


MAX_FEATURE_ROWS = 100_000


MAX_FOLDS = 366


MIN_TEMPERATURE_C = -100.0


MAX_TEMPERATURE_C = 70.0


MIN_DEGREE_BASE_C = -50.0


MAX_DEGREE_BASE_C = 50.0


MAX_DEGREE_DAY_VALUE = 10_000.0


MAX_DEMAND_VALUE = 1_000_000_000.0


class WeatherDemandInputError(ValueError):
    """Raised when weather or demand input violates the frozen contract."""


class AmbiguousWeatherInputError(WeatherDemandInputError):
    """Raised when more than one input could legitimately satisfy a selection."""


class SelectionEvidenceUnavailableError(WeatherDemandInputError):
    """Raised when selection or interval evidence is consumed before it exists."""

    code = "SELECTION_EVIDENCE_UNAVAILABLE"


class WeatherPredictionInputError(WeatherDemandInputError):
    """Base refusal for a prediction that cannot be made from the frozen result."""


class DemandTargetLabelBasisError(WeatherDemandInputError):
    """Raised when a target-label clock/basis is malformed or inconsistent."""

    code = "DEMAND_TARGET_LABEL_BASIS_INVALID"


class RetrospectiveTargetLabelConsumptionError(WeatherPredictionInputError):
    """Raised when a selected research label basis is consumed by prediction."""

    code = "RETROSPECTIVE_TARGET_LABEL_UNSUPPORTED"


class MissingWeatherFeatureError(WeatherPredictionInputError):
    """Raised when a weather model is asked to predict without a required column."""

    code = "MISSING_WEATHER_FEATURE"


class NegativeDemandEstimateError(WeatherPredictionInputError):
    """Raised rather than silently clamping a negative native-unit estimate."""

    code = "NEGATIVE_DEMAND_ESTIMATE"


class MissingNumpyError(RuntimeError):
    """Typed failure for the optional, lazily imported NumPy dependency."""

    code = "NUMPY_NOT_INSTALLED"
    dependency = "numpy"

    def __init__(self) -> None:
        super().__init__(
            "NumPy is required for demand fitting. Install the separately reviewed "
            "NumPy lock; this module does not add or install dependencies."
        )


class ValidationBasis(StrEnum):
    """What the out-of-sample evidence actually is."""

    SYNTHETIC_NOT_REAL = "SYNTHETIC_NOT_REAL"
    REALIZED_WEATHER_CALIBRATION = "REALIZED_WEATHER_CALIBRATION"
    GENUINE_FORECAST_VINTAGE_OOS = "GENUINE_FORECAST_VINTAGE_OOS"


class DemandTargetLabelBasis(StrEnum):
    """How a demand target's label clock is interpreted.

    ``ACTUAL_RECEIPT`` is the default and uses ``DemandTargetRow.available_at``
    exactly. ``RETROSPECTIVE_PROVIDER_APPLICABILITY_RESEARCH`` is an explicit
    research-only basis that uses the separate ``label_at`` provider clock; it is
    not first-publication proof, genuine OOS or production evidence.
    """

    ACTUAL_RECEIPT = "ACTUAL_RECEIPT"
    RETROSPECTIVE_PROVIDER_APPLICABILITY_RESEARCH = (
        "RETROSPECTIVE_PROVIDER_APPLICABILITY_RESEARCH"
    )


DEMAND_TARGET_LABEL_METHOD_VERSION = "demand-target-effective-label-clock/v1"


FINAL_TARGET_TRUTH_LABEL = "FINAL_KNOWN_AT_ANALYSIS_AS_OF"


class ModelKind(StrEnum):
    """Fitted model family."""

    CALENDAR_BASELINE = "CALENDAR_BASELINE"
    WEATHER_CALENDAR_RIDGE = "WEATHER_CALENDAR_RIDGE"


class ModelSelectionStatus(StrEnum):
    """Measured outcome of baseline-versus-candidate comparison."""

    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    BASELINE_RETAINED = "BASELINE_RETAINED"
    CANDIDATE_SELECTED = "CANDIDATE_SELECTED"


class ModelUseStatus(StrEnum):
    """Use label; no value in this module is production-promoted."""

    CALENDAR_BASELINE_REFERENCE = "CALENDAR_BASELINE_REFERENCE"
    UNVALIDATED_OOS_RESEARCH_OUTPUT = "UNVALIDATED_OOS_RESEARCH_OUTPUT"


class PromotionStatus(StrEnum):
    """Promotion is always withheld by this core."""

    NOT_PROMOTED = "NOT_PROMOTED"


def _text(value: object, field_name: str) -> str:
    """Return a non-empty stripped string or refuse the value."""

    if not isinstance(value, str) or not value.strip():
        raise WeatherDemandInputError(f"{field_name} must be a non-empty string")
    return value.strip()


def _utc(value: datetime, field_name: str) -> datetime:
    """Require an aware datetime and normalize it to UTC."""

    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise WeatherDemandInputError(f"{field_name} must be an aware UTC datetime")
    return value.astimezone(UTC)


def _number(value: float, field_name: str, *, minimum: float, maximum: float) -> float:
    """Require a finite bounded int/float and return it as float."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WeatherDemandInputError(f"{field_name} must be numeric")
    resolved = float(value)
    if not math.isfinite(resolved) or resolved < minimum or resolved > maximum:
        raise WeatherDemandInputError(f"{field_name} must be finite and in [{minimum}, {maximum}]")
    return resolved


def _integer(value: int, field_name: str, *, minimum: int, maximum: int) -> int:
    """Require a bounded integer (booleans are not integers here)."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise WeatherDemandInputError(f"{field_name} must be an integer")
    if value < minimum or value > maximum:
        raise WeatherDemandInputError(f"{field_name} must be in [{minimum}, {maximum}]")
    return value


def _validate_calendar(calendar: str) -> str:
    """Resolve a frozen gas-day calendar version or propagate its refusal."""

    resolved = _text(calendar, "calendar")
    gas_day_start_for_date(date(2020, 1, 1), resolved)
    return resolved


def _canonical_hash(payload: dict[str, object]) -> str:
    """Hash a canonical JSON payload with deterministic key ordering."""

    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
