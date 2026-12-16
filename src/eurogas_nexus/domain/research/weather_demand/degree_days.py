"""Point-in-time degree days from weighted location temperatures (pure Python, no NumPy)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from eurogas_nexus.domain.market.gas_day import (
    DEFAULT_GAS_DAY_CALENDAR,
    gas_day_start_for_date,
)
from eurogas_nexus.domain.ontology.vocabulary import (
    TemperatureDerivationMethod,
    TemperatureInputType,
    WeatherFeature,
)
from eurogas_nexus.domain.research.weather_demand._common import (
    DEGREE_DAY_METHOD_VERSION,
    MAX_DEGREE_BASE_C,
    MAX_DEGREE_DAY_VALUE,
    MAX_TEMPERATURE_C,
    MAX_TEMPERATURE_INTERVALS,
    MAX_WEATHER_DAYS,
    MIN_DEGREE_BASE_C,
    MIN_TEMPERATURE_C,
    AmbiguousWeatherInputError,
    WeatherDemandInputError,
    _canonical_hash,
    _integer,
    _number,
    _text,
    _utc,
    _validate_calendar,
)


def _format_vintage(vintage: ForecastVintageRef) -> str:
    """Return a stable compact forecast-vintage reference."""

    return f"{vintage.provider}/{vintage.model}/{vintage.run_id}@{vintage.issued_at.isoformat()}"


@dataclass(frozen=True)
class RegionLocationWeight:
    """One explicit non-negative location weight in an exactly weighted region."""

    location_id: str
    weight: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "location_id", _text(self.location_id, "location_id"))
        if not isinstance(self.weight, Decimal):
            raise WeatherDemandInputError("location weight must be Decimal, not float text")
        if not self.weight.is_finite() or self.weight < 0 or self.weight > 1:
            raise WeatherDemandInputError("location weight must be finite and in [0, 1]")


@dataclass(frozen=True)
class ForecastVintageRef:
    """Provider, model, run and issue identity for one immutable forecast vintage."""

    provider: str
    model: str
    run_id: str
    issued_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider", _text(self.provider, "provider"))
        object.__setattr__(self, "model", _text(self.model, "model"))
        object.__setattr__(self, "run_id", _text(self.run_id, "run_id"))
        object.__setattr__(self, "issued_at", _utc(self.issued_at, "issued_at"))


@dataclass(frozen=True)
class ForecastTemperatureInterval:
    """A forecast mean temperature over a half-open UTC interval.

    ``issued_at`` is forecast issue time and ``available_at`` is the independent
    provider-availability evidence. The valid interval may be wholly in the
    future relative to a prediction origin; eligibility is based on issue and
    availability, never on ``valid_start <= origin``.

    ``temporal_method`` is required provenance. A provider-supplied interval mean
    and an explicitly derived hold are different inputs even when their numeric
    means coincide; this module never converts an instant into a held mean.
    """

    location_id: str
    start_utc: datetime
    end_utc: datetime
    mean_temperature_c: float
    issued_at: datetime
    available_at: datetime
    provider: str
    model: str
    run_id: str
    source_ref: str
    temporal_method: TemperatureDerivationMethod

    def __post_init__(self) -> None:
        object.__setattr__(self, "location_id", _text(self.location_id, "location_id"))
        start = _utc(self.start_utc, "start_utc")
        end = _utc(self.end_utc, "end_utc")
        issued = _utc(self.issued_at, "issued_at")
        available = _utc(self.available_at, "available_at")
        if start >= end:
            raise WeatherDemandInputError("temperature interval start must precede end")
        if (end - start) > timedelta(days=31):
            raise WeatherDemandInputError("temperature interval exceeds 31 days")
        if issued > available:
            raise WeatherDemandInputError("forecast available_at cannot precede issued_at")
        object.__setattr__(self, "start_utc", start)
        object.__setattr__(self, "end_utc", end)
        object.__setattr__(self, "issued_at", issued)
        object.__setattr__(self, "available_at", available)
        object.__setattr__(
            self,
            "mean_temperature_c",
            _number(
                self.mean_temperature_c,
                "mean_temperature_c",
                minimum=MIN_TEMPERATURE_C,
                maximum=MAX_TEMPERATURE_C,
            ),
        )
        object.__setattr__(self, "provider", _text(self.provider, "provider"))
        object.__setattr__(self, "model", _text(self.model, "model"))
        object.__setattr__(self, "run_id", _text(self.run_id, "run_id"))
        object.__setattr__(self, "source_ref", _text(self.source_ref, "source_ref"))
        try:
            temporal_method = TemperatureDerivationMethod(self.temporal_method)
        except ValueError as exc:
            raise WeatherDemandInputError("unsupported temporal derivation method") from exc
        object.__setattr__(self, "temporal_method", temporal_method)

    @property
    def input_type(self) -> TemperatureInputType:
        """Return the immutable forecast label."""

        return TemperatureInputType.FORECAST_VINTAGE

    @property
    def vintage(self) -> ForecastVintageRef:
        """Return the structured forecast-vintage reference."""

        return ForecastVintageRef(
            provider=self.provider,
            model=self.model,
            run_id=self.run_id,
            issued_at=self.issued_at,
        )


@dataclass(frozen=True)
class RealizedTemperatureInterval:
    """A realized mean temperature over a half-open UTC interval.

    This is observation-derived evidence and is deliberately a different type
    from :class:`ForecastTemperatureInterval`; a forecast cannot be relabelled as
    observed and a realized series cannot claim a forecast vintage.

    ``temporal_method`` is required provenance, exactly as for forecast
    intervals. A realized series must not claim a provider interval mean when it
    was actually constructed by holding an instant.
    """

    location_id: str
    start_utc: datetime
    end_utc: datetime
    mean_temperature_c: float
    available_at: datetime
    source_ref: str
    temporal_method: TemperatureDerivationMethod

    def __post_init__(self) -> None:
        object.__setattr__(self, "location_id", _text(self.location_id, "location_id"))
        start = _utc(self.start_utc, "start_utc")
        end = _utc(self.end_utc, "end_utc")
        available = _utc(self.available_at, "available_at")
        if start >= end:
            raise WeatherDemandInputError("temperature interval start must precede end")
        if available < end:
            raise WeatherDemandInputError("realized interval cannot be available before it ends")
        object.__setattr__(self, "start_utc", start)
        object.__setattr__(self, "end_utc", end)
        object.__setattr__(self, "available_at", available)
        object.__setattr__(
            self,
            "mean_temperature_c",
            _number(
                self.mean_temperature_c,
                "mean_temperature_c",
                minimum=MIN_TEMPERATURE_C,
                maximum=MAX_TEMPERATURE_C,
            ),
        )
        object.__setattr__(self, "source_ref", _text(self.source_ref, "source_ref"))
        try:
            temporal_method = TemperatureDerivationMethod(self.temporal_method)
        except ValueError as exc:
            raise WeatherDemandInputError("unsupported temporal derivation method") from exc
        object.__setattr__(self, "temporal_method", temporal_method)

    @property
    def input_type(self) -> TemperatureInputType:
        """Return the immutable realized label."""

        return TemperatureInputType.REALIZED_OBSERVATION


TemperatureInterval = ForecastTemperatureInterval | RealizedTemperatureInterval


def _decimal_identity(value: Decimal) -> str:
    """Return a canonical exact string for a Decimal weight in policy hashes."""

    if value == 0:
        return "0"
    return format(value.normalize(), "f")


@dataclass(frozen=True)
class DegreeDayPolicy:
    """Explicit degree-day bases and no-interpolation coverage policy."""

    heating_base_c: float
    cooling_base_c: float
    max_gap_minutes: int
    min_covered_fraction: float
    method_version: str = DEGREE_DAY_METHOD_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "heating_base_c",
            _number(
                self.heating_base_c,
                "heating_base_c",
                minimum=MIN_DEGREE_BASE_C,
                maximum=MAX_DEGREE_BASE_C,
            ),
        )
        object.__setattr__(
            self,
            "cooling_base_c",
            _number(
                self.cooling_base_c,
                "cooling_base_c",
                minimum=MIN_DEGREE_BASE_C,
                maximum=MAX_DEGREE_BASE_C,
            ),
        )
        object.__setattr__(
            self,
            "max_gap_minutes",
            _integer(self.max_gap_minutes, "max_gap_minutes", minimum=0, maximum=10_080),
        )
        object.__setattr__(
            self,
            "min_covered_fraction",
            _number(
                self.min_covered_fraction,
                "min_covered_fraction",
                minimum=0.0,
                maximum=1.0,
            ),
        )
        if self.method_version != DEGREE_DAY_METHOD_VERSION:
            raise WeatherDemandInputError("unsupported degree-day method version")

    @property
    def max_gap_seconds(self) -> float:
        """Return the explicit maximum internal/edge gap in seconds."""

        return float(self.max_gap_minutes) * 60.0


@dataclass(frozen=True)
class DegreeDayFeaturePolicy:
    """Typed immutable identity of the degree-day features a model may consume.

    Region, exact location weights, bases, calendar, coverage policy and temporal
    derivation method are all required. There is no default region or weight.
    ``policy_hash`` is a stable fingerprint over this structured identity, not
    over caller free text or over a particular day's feature values.
    """

    region: str
    heating_base_c: float
    cooling_base_c: float
    max_gap_minutes: int
    min_covered_fraction: float
    location_weights: tuple[RegionLocationWeight, ...]
    gas_day_calendar: str
    temporal_method: TemperatureDerivationMethod
    method_version: str = DEGREE_DAY_METHOD_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "region", _text(self.region, "region"))
        object.__setattr__(
            self,
            "heating_base_c",
            _number(
                self.heating_base_c,
                "heating_base_c",
                minimum=MIN_DEGREE_BASE_C,
                maximum=MAX_DEGREE_BASE_C,
            ),
        )
        object.__setattr__(
            self,
            "cooling_base_c",
            _number(
                self.cooling_base_c,
                "cooling_base_c",
                minimum=MIN_DEGREE_BASE_C,
                maximum=MAX_DEGREE_BASE_C,
            ),
        )
        object.__setattr__(
            self,
            "max_gap_minutes",
            _integer(self.max_gap_minutes, "max_gap_minutes", minimum=0, maximum=10_080),
        )
        object.__setattr__(
            self,
            "min_covered_fraction",
            _number(
                self.min_covered_fraction,
                "min_covered_fraction",
                minimum=0.0,
                maximum=1.0,
            ),
        )
        weights = tuple(self.location_weights)
        if not weights:
            raise WeatherDemandInputError("at least one location weight is required")
        if any(not isinstance(weight, RegionLocationWeight) for weight in weights):
            raise WeatherDemandInputError("unsupported location weight type")
        location_ids = [weight.location_id for weight in weights]
        if len(set(location_ids)) != len(location_ids):
            raise WeatherDemandInputError("location weights contain duplicate locations")
        total = sum((weight.weight for weight in weights), Decimal("0"))
        if total != Decimal("1"):
            raise WeatherDemandInputError("location weights must sum exactly to 1")
        object.__setattr__(self, "location_weights", weights)
        object.__setattr__(self, "gas_day_calendar", _validate_calendar(self.gas_day_calendar))
        try:
            temporal_method = TemperatureDerivationMethod(self.temporal_method)
        except ValueError as exc:
            raise WeatherDemandInputError("unsupported temporal derivation method") from exc
        object.__setattr__(self, "temporal_method", temporal_method)
        if self.method_version != DEGREE_DAY_METHOD_VERSION:
            raise WeatherDemandInputError("unsupported degree-day method version")

    @property
    def policy_hash(self) -> str:
        """Return the stable structured fingerprint of this feature policy."""

        ordered_weights = sorted(self.location_weights, key=lambda item: item.location_id)
        return _canonical_hash(
            {
                "schema": "degree-day-feature-policy/v1",
                "method_version": self.method_version,
                "region": self.region,
                "heating_base_c": self.heating_base_c,
                "cooling_base_c": self.cooling_base_c,
                "max_gap_minutes": self.max_gap_minutes,
                "min_covered_fraction": self.min_covered_fraction,
                "gas_day_calendar": self.gas_day_calendar,
                "temporal_method": self.temporal_method.value,
                "location_weights": [
                    [weight.location_id, _decimal_identity(weight.weight)]
                    for weight in ordered_weights
                ],
            }
        )


@dataclass(frozen=True)
class DegreeDayRequest:
    """A typed request for one region, calendar version and prediction origin.

    Weights are exact ``Decimal`` values and must sum to exactly one. Every
    interval location must have an explicit weight. All intervals must be either
    forecast vintages or realized observations, never a mixture.
    """

    region: str
    gas_days: tuple[date, ...]
    prediction_origin: datetime
    location_weights: tuple[RegionLocationWeight, ...]
    intervals: tuple[TemperatureInterval, ...]
    calendar: str = DEFAULT_GAS_DAY_CALENDAR
    forecast_vintage: ForecastVintageRef | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "region", _text(self.region, "region"))
        object.__setattr__(self, "prediction_origin", _utc(self.prediction_origin, "origin"))
        object.__setattr__(self, "calendar", _validate_calendar(self.calendar))
        days = tuple(self.gas_days)
        if not days or len(days) > MAX_WEATHER_DAYS:
            raise WeatherDemandInputError(f"gas_days must contain 1..{MAX_WEATHER_DAYS} dates")
        if any(not isinstance(day, date) or isinstance(day, datetime) for day in days):
            raise WeatherDemandInputError("gas_days must contain date values")
        if len(set(days)) != len(days):
            raise WeatherDemandInputError("gas_days contains duplicate dates")
        object.__setattr__(self, "gas_days", tuple(sorted(days)))

        weights = tuple(self.location_weights)
        if not weights:
            raise WeatherDemandInputError("at least one location weight is required")
        location_ids = [weight.location_id for weight in weights]
        if len(set(location_ids)) != len(location_ids):
            raise WeatherDemandInputError("location weights contain duplicate locations")
        total = sum((weight.weight for weight in weights), Decimal("0"))
        if total != Decimal("1"):
            raise WeatherDemandInputError("location weights must sum exactly to 1")
        object.__setattr__(self, "location_weights", weights)

        intervals = tuple(self.intervals)
        if not intervals or len(intervals) > MAX_TEMPERATURE_INTERVALS:
            raise WeatherDemandInputError(
                f"intervals must contain 1..{MAX_TEMPERATURE_INTERVALS} values"
            )
        if any(
            not isinstance(interval, (ForecastTemperatureInterval, RealizedTemperatureInterval))
            for interval in intervals
        ):
            raise WeatherDemandInputError("unsupported temperature interval type")
        kinds = {interval.input_type for interval in intervals}
        if len(kinds) != 1:
            raise WeatherDemandInputError(
                "forecast and realized temperatures cannot be mixed in one request"
            )
        temporal_methods = {interval.temporal_method for interval in intervals}
        if len(temporal_methods) != 1:
            raise WeatherDemandInputError(
                "provider interval means and explicitly derived holds cannot be mixed "
                "in one request"
            )
        allowed_locations = set(location_ids)
        if any(interval.location_id not in allowed_locations for interval in intervals):
            raise WeatherDemandInputError("temperature interval has no explicit region weight")
        if kinds == {TemperatureInputType.REALIZED_OBSERVATION} and self.forecast_vintage:
            raise WeatherDemandInputError("realized observations cannot name a forecast vintage")
        if self.forecast_vintage is not None and not isinstance(
            self.forecast_vintage, ForecastVintageRef
        ):
            raise WeatherDemandInputError("forecast_vintage must be a ForecastVintageRef")
        object.__setattr__(self, "intervals", intervals)


@dataclass(frozen=True)
class DailyLocationCoverage:
    """Per-location coverage and degree-day evidence for one gas day."""

    location_id: str
    weight: Decimal
    covered_fraction: float
    largest_gap_seconds: float
    available_at: datetime | None
    mean_temperature_c: float | None
    daily_mean_hdd: float | None
    daily_mean_cdd: float | None
    heating_degree_day_integral: float | None
    cooling_degree_day_integral: float | None
    complete: bool
    missing_reason: str | None
    source_refs: tuple[str, ...]


@dataclass(frozen=True)
class DailyDegreeDay:
    """One gas day with separately named daily-mean and time-integral outputs."""

    gas_day: date
    gas_day_start_utc: datetime
    gas_day_end_utc: datetime
    duration_hours: float
    daily_mean_temperature_c: float | None
    daily_mean_hdd: float | None
    daily_mean_cdd: float | None
    time_integral_heating_degree_day: float | None
    time_integral_cooling_degree_day: float | None
    covered_fraction: float
    coverage_complete: bool
    missing_reason: str | None
    available_at: datetime | None
    source_refs: tuple[str, ...]
    locations: tuple[DailyLocationCoverage, ...]

    def named_values(self) -> dict[str, float | None]:
        """Return outputs keyed by their frozen public feature names."""

        return {
            "DAILY_MEAN_HDD": self.daily_mean_hdd,
            "DAILY_MEAN_CDD": self.daily_mean_cdd,
            "TIME_INTEGRAL_HEATING_DEGREE_DAY": self.time_integral_heating_degree_day,
            "TIME_INTEGRAL_COOLING_DEGREE_DAY": self.time_integral_cooling_degree_day,
        }


def _feature_policy(
    request: DegreeDayRequest, policy: DegreeDayPolicy
) -> DegreeDayFeaturePolicy:
    """Build the feature identity from the actual request and degree-day policy."""

    return DegreeDayFeaturePolicy(
        region=request.region,
        heating_base_c=policy.heating_base_c,
        cooling_base_c=policy.cooling_base_c,
        max_gap_minutes=policy.max_gap_minutes,
        min_covered_fraction=policy.min_covered_fraction,
        location_weights=request.location_weights,
        gas_day_calendar=request.calendar,
        temporal_method=request.intervals[0].temporal_method,
        method_version=policy.method_version,
    )


@dataclass(frozen=True)
class DailyWeatherFeature:
    """One point-in-time weather feature row with its full degree-day identity."""

    gas_day: date
    input_type: TemperatureInputType
    daily_mean_hdd: float | None
    daily_mean_cdd: float | None
    heating_degree_day_integral: float | None
    cooling_degree_day_integral: float | None
    available_at: datetime
    prediction_origin: datetime
    source_ref: str
    feature_policy: DegreeDayFeaturePolicy
    forecast_vintage: ForecastVintageRef | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.gas_day, date) or isinstance(self.gas_day, datetime):
            raise WeatherDemandInputError("gas_day must be a date")
        if not isinstance(self.feature_policy, DegreeDayFeaturePolicy):
            raise WeatherDemandInputError(
                "feature_policy must be a DegreeDayFeaturePolicy"
            )
        object.__setattr__(self, "input_type", TemperatureInputType(self.input_type))
        object.__setattr__(self, "available_at", _utc(self.available_at, "available_at"))
        object.__setattr__(
            self, "prediction_origin", _utc(self.prediction_origin, "prediction_origin")
        )
        object.__setattr__(self, "source_ref", _text(self.source_ref, "source_ref"))
        if self.available_at > self.prediction_origin:
            raise WeatherDemandInputError("weather feature was not available at its origin")
        if self.input_type is TemperatureInputType.FORECAST_VINTAGE:
            if not isinstance(self.forecast_vintage, ForecastVintageRef):
                raise WeatherDemandInputError("forecast feature requires a vintage reference")
            if self.forecast_vintage.issued_at > self.available_at:
                raise WeatherDemandInputError("feature availability precedes its issue time")
        elif self.forecast_vintage is not None:
            raise WeatherDemandInputError("realized feature cannot carry a forecast vintage")
        for name in (
            "daily_mean_hdd",
            "daily_mean_cdd",
            "heating_degree_day_integral",
            "cooling_degree_day_integral",
        ):
            value = getattr(self, name)
            if value is None:
                continue
            resolved = _number(
                value,
                name,
                minimum=0.0,
                maximum=MAX_DEGREE_DAY_VALUE,
            )
            object.__setattr__(self, name, resolved)

    @property
    def region(self) -> str:
        """Return the feature region from the frozen feature policy."""

        return self.feature_policy.region

    @property
    def gas_day_calendar(self) -> str:
        """Return the gas-day calendar identity from the frozen feature policy."""

        return self.feature_policy.gas_day_calendar

    @property
    def method_version(self) -> str:
        """Return the degree-day method version from the frozen feature policy."""

        return self.feature_policy.method_version

    @property
    def temporal_method(self) -> TemperatureDerivationMethod:
        """Return the required temporal derivation method."""

        return self.feature_policy.temporal_method

    @property
    def feature_policy_hash(self) -> str:
        """Return the stable fingerprint of the frozen feature policy."""

        return self.feature_policy.policy_hash

    def value_for(self, feature: WeatherFeature) -> float | None:
        """Return the requested weather column without inventing a value."""

        return {
            WeatherFeature.HDD_MEAN: self.daily_mean_hdd,
            WeatherFeature.CDD_MEAN: self.daily_mean_cdd,
            WeatherFeature.HDD_INTEGRAL: self.heating_degree_day_integral,
            WeatherFeature.CDD_INTEGRAL: self.cooling_degree_day_integral,
        }[WeatherFeature(feature)]


@dataclass(frozen=True)
class DegreeDayResult:
    """Frozen degree-day result with one selected vintage and explicit coverage."""

    region: str
    input_type: TemperatureInputType
    prediction_origin: datetime
    gas_day_calendar: str
    feature_policy: DegreeDayFeaturePolicy
    heating_base_c: float
    cooling_base_c: float
    max_gap_seconds: float
    min_covered_fraction: float
    selected_vintage: ForecastVintageRef | None
    method_version: str
    daily: tuple[DailyDegreeDay, ...]
    source_refs: tuple[str, ...]

    @property
    def feature_policy_hash(self) -> str:
        """Return the stable fingerprint of the actual request/policy identity."""

        return self.feature_policy.policy_hash

    def feature_rows(self) -> tuple[DailyWeatherFeature, ...]:
        """Return complete days as labelled point-in-time feature rows."""

        rows: list[DailyWeatherFeature] = []
        for day in self.daily:
            values = (
                day.daily_mean_hdd,
                day.daily_mean_cdd,
                day.time_integral_heating_degree_day,
                day.time_integral_cooling_degree_day,
            )
            if any(value is None for value in values):
                continue
            available = day.available_at or self.prediction_origin
            rows.append(
                DailyWeatherFeature(
                    gas_day=day.gas_day,
                    input_type=self.input_type,
                    daily_mean_hdd=day.daily_mean_hdd,
                    daily_mean_cdd=day.daily_mean_cdd,
                    heating_degree_day_integral=day.time_integral_heating_degree_day,
                    cooling_degree_day_integral=day.time_integral_cooling_degree_day,
                    available_at=available,
                    prediction_origin=self.prediction_origin,
                    source_ref="|".join(day.source_refs),
                    feature_policy=self.feature_policy,
                    forecast_vintage=self.selected_vintage,
                )
            )
        return tuple(rows)


def _select_forecast(
    request: DegreeDayRequest,
) -> tuple[tuple[ForecastTemperatureInterval, ...], ForecastVintageRef | None]:
    """Select exactly one forecast vintage available at the prediction origin."""

    eligible = [
        interval
        for interval in request.intervals
        if isinstance(interval, ForecastTemperatureInterval)
        and interval.issued_at <= request.prediction_origin
        and interval.available_at <= request.prediction_origin
    ]
    groups: dict[tuple[str, str, str, datetime], list[ForecastTemperatureInterval]] = {}
    for interval in eligible:
        key = (interval.provider, interval.model, interval.run_id, interval.issued_at)
        groups.setdefault(key, []).append(interval)

    if request.forecast_vintage is not None:
        requested = request.forecast_vintage
        key = (requested.provider, requested.model, requested.run_id, requested.issued_at)
        selected = groups.get(key)
        if not selected:
            raise WeatherDemandInputError(
                "requested forecast vintage was not issued and available by the origin"
            )
        return tuple(sorted(selected, key=lambda item: item.start_utc)), requested

    if not groups:
        return (), None

    ranks = {
        key: (key[3], max(interval.available_at for interval in values))
        for key, values in groups.items()
    }
    best = max(ranks.values())
    winners = [key for key, rank in ranks.items() if rank == best]
    if len(winners) != 1:
        raise AmbiguousWeatherInputError(
            "multiple latest forecast vintages are equally available; select one explicitly"
        )
    key = winners[0]
    selected = groups[key]
    vintage = ForecastVintageRef(
        provider=key[0],
        model=key[1],
        run_id=key[2],
        issued_at=key[3],
    )
    return tuple(sorted(selected, key=lambda item: item.start_utc)), vintage


def _assert_non_overlapping(intervals: tuple[TemperatureInterval, ...]) -> None:
    """Refuse overlapping or duplicate intervals per location within one vintage."""

    by_location: dict[str, list[TemperatureInterval]] = {}
    for interval in intervals:
        by_location.setdefault(interval.location_id, []).append(interval)
    for location_id, values in by_location.items():
        ordered = sorted(values, key=lambda item: item.start_utc)
        for index in range(1, len(ordered)):
            previous = ordered[index - 1]
            current = ordered[index]
            if current.start_utc < previous.end_utc:
                raise AmbiguousWeatherInputError(
                    f"overlapping or duplicate temperature intervals for {location_id}"
                )


def _location_metrics(
    location: RegionLocationWeight,
    day_start: datetime,
    day_end: datetime,
    intervals: tuple[TemperatureInterval, ...],
    policy: DegreeDayPolicy,
) -> DailyLocationCoverage:
    """Calculate one location's covered pieces without interpolation."""

    clipped: list[tuple[datetime, datetime, TemperatureInterval]] = []
    for interval in intervals:
        if interval.location_id != location.location_id:
            continue
        start = max(interval.start_utc, day_start)
        end = min(interval.end_utc, day_end)
        if start < end:
            clipped.append((start, end, interval))
    clipped.sort(key=lambda item: item[0])
    duration_seconds = (day_end - day_start).total_seconds()
    if not clipped:
        return DailyLocationCoverage(
            location_id=location.location_id,
            weight=location.weight,
            covered_fraction=0.0,
            largest_gap_seconds=duration_seconds,
            available_at=None,
            mean_temperature_c=None,
            daily_mean_hdd=None,
            daily_mean_cdd=None,
            heating_degree_day_integral=None,
            cooling_degree_day_integral=None,
            complete=False,
            missing_reason="NO_LOCATION_INTERVALS",
            source_refs=(),
        )

    covered_seconds = 0.0
    largest_gap = 0.0
    cursor = day_start
    for start, end, _ in clipped:
        if start > cursor:
            largest_gap = max(largest_gap, (start - cursor).total_seconds())
        covered_seconds += (end - start).total_seconds()
        cursor = max(cursor, end)
    if cursor < day_end:
        largest_gap = max(largest_gap, (day_end - cursor).total_seconds())
    fraction = covered_seconds / duration_seconds if duration_seconds > 0 else 0.0
    complete = (
        covered_seconds > 0
        and largest_gap <= policy.max_gap_seconds + 1e-9
        and fraction + 1e-12 >= policy.min_covered_fraction
    )
    source_refs = tuple(sorted({interval.source_ref for _, _, interval in clipped}))
    available_at = max(interval.available_at for _, _, interval in clipped)
    if not complete:
        reason = (
            "MAX_GAP_EXCEEDED"
            if largest_gap > policy.max_gap_seconds + 1e-9
            else "COVERAGE_BELOW_MINIMUM"
        )
        return DailyLocationCoverage(
            location_id=location.location_id,
            weight=location.weight,
            covered_fraction=fraction,
            largest_gap_seconds=largest_gap,
            available_at=available_at,
            mean_temperature_c=None,
            daily_mean_hdd=None,
            daily_mean_cdd=None,
            heating_degree_day_integral=None,
            cooling_degree_day_integral=None,
            complete=False,
            missing_reason=reason,
            source_refs=source_refs,
        )

    mean_temperature = (
        math.fsum(
            (end - start).total_seconds() * interval.mean_temperature_c
            for start, end, interval in clipped
        )
        / covered_seconds
    )
    # A day the policy accepts as complete may still have uncovered seconds (an allowed
    # gap, min_covered_fraction < 1). The daily mean already averages over the covered
    # seconds only; the integral must make the same assumption for the gap, otherwise
    # it shrinks with every missing hour (21 of 24 h covered at a constant 8 C, base 18:
    # 8.75 instead of 10.0) and a model reads a data gap as warmer weather.
    day_scale = duration_seconds / covered_seconds
    heating_degree_seconds = math.fsum(
        (end - start).total_seconds()
        * max(0.0, policy.heating_base_c - interval.mean_temperature_c)
        for start, end, interval in clipped
    )
    cooling_degree_seconds = math.fsum(
        (end - start).total_seconds()
        * max(0.0, interval.mean_temperature_c - policy.cooling_base_c)
        for start, end, interval in clipped
    )
    return DailyLocationCoverage(
        location_id=location.location_id,
        weight=location.weight,
        covered_fraction=fraction,
        largest_gap_seconds=largest_gap,
        available_at=available_at,
        mean_temperature_c=mean_temperature,
        daily_mean_hdd=max(0.0, policy.heating_base_c - mean_temperature),
        daily_mean_cdd=max(0.0, mean_temperature - policy.cooling_base_c),
        heating_degree_day_integral=heating_degree_seconds * day_scale / 86_400.0,
        cooling_degree_day_integral=cooling_degree_seconds * day_scale / 86_400.0,
        complete=True,
        missing_reason=None,
        source_refs=source_refs,
    )


def compute_degree_days(request: DegreeDayRequest, policy: DegreeDayPolicy) -> DegreeDayResult:
    """Compute explicit daily-mean and true-time-integral degree-day features.

    一个 prediction origin 只选择一个最新且已发布的共同预报 vintage；不会用
    更早的 run 填补缺口。覆盖不足的日期四个数值全部为 ``None``，不会写成零。
    """

    if not isinstance(request, DegreeDayRequest):
        raise TypeError("request must be a DegreeDayRequest")
    if not isinstance(policy, DegreeDayPolicy):
        raise TypeError("policy must be a DegreeDayPolicy")

    if request.intervals and isinstance(request.intervals[0], ForecastTemperatureInterval):
        selected, vintage = _select_forecast(request)
        selected_intervals: tuple[TemperatureInterval, ...] = selected
    else:
        selected_intervals = tuple(
            interval
            for interval in request.intervals
            if isinstance(interval, RealizedTemperatureInterval)
            and interval.available_at <= request.prediction_origin
        )
        vintage = None
    _assert_non_overlapping(selected_intervals)

    daily: list[DailyDegreeDay] = []
    source_refs: set[str] = set()
    for gas_day in request.gas_days:
        day_start = gas_day_start_for_date(gas_day, request.calendar)
        day_end = gas_day_start_for_date(gas_day + timedelta(days=1), request.calendar)
        duration_hours = (day_end - day_start).total_seconds() / 3_600.0
        locations = tuple(
            _location_metrics(location, day_start, day_end, selected_intervals, policy)
            for location in request.location_weights
        )
        active = tuple(location for location in locations if location.weight > 0)
        covered_fraction = math.fsum(
            float(location.weight) * location.covered_fraction for location in active
        )
        complete = bool(active) and all(location.complete for location in active)
        day_source_refs = tuple(
            sorted({ref for location in active for ref in location.source_refs})
        )
        source_refs.update(day_source_refs)
        available_values = [
            location.available_at for location in active if location.available_at is not None
        ]
        available_at = max(available_values) if available_values else None

        if complete:
            mean_temperature = math.fsum(
                float(location.weight) * (location.mean_temperature_c or 0.0) for location in active
            )
            daily_hdd = math.fsum(
                float(location.weight) * (location.daily_mean_hdd or 0.0) for location in active
            )
            daily_cdd = math.fsum(
                float(location.weight) * (location.daily_mean_cdd or 0.0) for location in active
            )
            heating_integral = math.fsum(
                float(location.weight) * (location.heating_degree_day_integral or 0.0)
                for location in active
            )
            cooling_integral = math.fsum(
                float(location.weight) * (location.cooling_degree_day_integral or 0.0)
                for location in active
            )
            missing_reason = None
        else:
            mean_temperature = None
            daily_hdd = None
            daily_cdd = None
            heating_integral = None
            cooling_integral = None
            missing_reason = (
                "NO_ELIGIBLE_TEMPERATURE_INPUT"
                if not selected_intervals
                else "INSUFFICIENT_COVERAGE"
            )

        daily.append(
            DailyDegreeDay(
                gas_day=gas_day,
                gas_day_start_utc=day_start,
                gas_day_end_utc=day_end,
                duration_hours=duration_hours,
                daily_mean_temperature_c=mean_temperature,
                daily_mean_hdd=daily_hdd,
                daily_mean_cdd=daily_cdd,
                time_integral_heating_degree_day=heating_integral,
                time_integral_cooling_degree_day=cooling_integral,
                covered_fraction=covered_fraction,
                coverage_complete=complete,
                missing_reason=missing_reason,
                available_at=available_at,
                source_refs=day_source_refs,
                locations=locations,
            )
        )

    return DegreeDayResult(
        region=request.region,
        input_type=request.intervals[0].input_type,
        prediction_origin=request.prediction_origin,
        gas_day_calendar=request.calendar,
        feature_policy=_feature_policy(request, policy),
        heating_base_c=policy.heating_base_c,
        cooling_base_c=policy.cooling_base_c,
        max_gap_seconds=policy.max_gap_seconds,
        min_covered_fraction=policy.min_covered_fraction,
        selected_vintage=vintage,
        method_version=policy.method_version,
        daily=tuple(daily),
        source_refs=tuple(sorted(source_refs)),
    )
