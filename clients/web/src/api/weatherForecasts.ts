/** Validation and query construction for bounded ECMWF weather forecast reads & disruption FX params. */

import type { DisruptionFxQuery, FetchWeatherForecastsOptions } from "./types/index";

const WEATHER_FORECAST_MAX_IDENTIFIERS = 256;
const WEATHER_FORECAST_MAX_SERIES_ID_LENGTH = 160;
const WEATHER_FORECAST_MAX_ENTITY_ID_LENGTH = 128;
const WEATHER_FORECAST_MAX_LIMIT = 256;
const WEATHER_FORECAST_MAX_WINDOW_MS = 32 * 24 * 60 * 60 * 1000;
const UTC_ISO_TIMESTAMP =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|z|[+-]00:00)$/;

export function fxParams(fx?: DisruptionFxQuery): Record<string, string> | undefined {
  if (!fx) return undefined;
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(fx)) {
    if (key === "eta_utc" || key === "berth_delay_hours") continue;
    if (value !== undefined && value !== "") out[key] = String(value);
  }
  if (fx.eta_utc) out.eta_utc = fx.eta_utc;
  if (fx.berth_delay_hours && fx.berth_delay_hours > 0) out.berth_delay_hours = String(fx.berth_delay_hours);
  return Object.keys(out).length ? out : undefined;
}

function forecastIdentifiers(
  value: unknown,
  name: string,
  maxLength: number,
): string[] {
  if (!Array.isArray(value) || value.length === 0) {
    throw new TypeError(`${name} must be a non-empty list of identifiers.`);
  }
  if (value.length > WEATHER_FORECAST_MAX_IDENTIFIERS) {
    throw new TypeError(
      `${name} must contain at most ${WEATHER_FORECAST_MAX_IDENTIFIERS} identifiers.`,
    );
  }
  return value.map((entry, index) => {
    if (typeof entry !== "string") {
      throw new TypeError(`${name}[${index}] must be a string identifier.`);
    }
    const identifier = entry.trim();
    if (!identifier) {
      throw new TypeError(`${name}[${index}] must not be empty.`);
    }
    if (identifier.length > maxLength) {
      throw new TypeError(
        `${name}[${index}] must be at most ${maxLength} characters.`,
      );
    }
    return identifier;
  });
}

function forecastUtcInstant(value: unknown, name: string): number {
  if (typeof value !== "string" || !UTC_ISO_TIMESTAMP.test(value.trim())) {
    throw new TypeError(`${name} must be an explicit UTC ISO-8601 timestamp.`);
  }
  const parsed = Date.parse(value.trim());
  if (!Number.isFinite(parsed)) {
    throw new TypeError(`${name} must be a valid UTC ISO-8601 timestamp.`);
  }
  return parsed;
}

export function buildWeatherForecastsQuery(options: FetchWeatherForecastsOptions): URLSearchParams {
  if (!options || typeof options !== "object") {
    throw new TypeError("Weather forecast options are required.");
  }

  const seriesIds = forecastIdentifiers(
    options.seriesIds,
    "seriesIds",
    WEATHER_FORECAST_MAX_SERIES_ID_LENGTH,
  );
  const entityIds = forecastIdentifiers(
    options.entityIds,
    "entityIds",
    WEATHER_FORECAST_MAX_ENTITY_ID_LENGTH,
  );
  const predictionOrigin = options.predictionOrigin;
  const validFrom = options.validFrom;
  const validTo = options.validTo;
  forecastUtcInstant(predictionOrigin, "predictionOrigin");
  const validFromMs = forecastUtcInstant(validFrom, "validFrom");
  const validToMs = forecastUtcInstant(validTo, "validTo");

  if (validToMs <= validFromMs) {
    throw new TypeError("validTo must be after validFrom.");
  }
  if (validToMs - validFromMs > WEATHER_FORECAST_MAX_WINDOW_MS) {
    throw new TypeError("The forecast validity window must not exceed 32 days.");
  }

  const limit = options.limit;
  if (
    typeof limit !== "number" ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > WEATHER_FORECAST_MAX_LIMIT
  ) {
    throw new TypeError(
      `limit must be an integer between 1 and ${WEATHER_FORECAST_MAX_LIMIT}.`,
    );
  }

  const params = new URLSearchParams();
  seriesIds.forEach((seriesId) => params.append("series_ids", seriesId));
  entityIds.forEach((entityId) => params.append("entity_ids", entityId));
  params.set("prediction_origin", predictionOrigin.trim());
  params.set("valid_from", validFrom.trim());
  params.set("valid_to", validTo.trim());
  params.set("limit", String(limit));
  return params;
}
