"""US Energy Information Administration (EIA) open data: Henry Hub daily spot.

EIA data is a US government work in the public domain; the API needs a free key
(``EIA_API_KEY``). Henry Hub is the reference for US LNG export economics (HH-linked
FOB pricing plus liquefaction) against TTF, NBP and JKM.

Series ``RNGWHHD``: Henry Hub natural gas spot price, USD/MMBtu, daily, published with
about a one-business-day lag.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import urlencode

EIA_API = "https://api.eia.gov/v2/natural-gas/pri/fut/data/"
EIA_STORAGE_API = "https://api.eia.gov/v2/natural-gas/stor/wkly/data/"
EIA_LNG_EXPORTS_API = "https://api.eia.gov/v2/natural-gas/move/expc/data/"
HENRY_HUB_SPOT_SERIES = "RNGWHHD"
WEEKLY_STORAGE_SERIES = "NW2_EPG0_SWO_R48_BCF"
US_LNG_EXPORTS_SERIES = "N9133US2"
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024


class EiaParseError(ValueError):
    """The response is not an EIA v2 data payload."""


@dataclass(frozen=True)
class EiaPrice:
    series: str
    day: date
    price: float
    unit: str

    def as_record(self, *, source_reference: str) -> dict[str, object]:
        start = datetime.combine(self.day, time.min, tzinfo=UTC)
        return {
            "observation_id": f"eia-{self.series.lower()}-{self.day.isoformat()}",
            "market_venue": "EIA",
            "product": "HH spot",
            "price": self.price,
            "unit": self.unit,
            "currency": "USD",
            "period_start_utc": start,
            "period_end_utc": start + timedelta(days=1),
            "observed_at_utc": datetime.combine(self.day, time(18), tzinfo=UTC),
            "source_system": "EIA",
            "source_reference": source_reference[:128],
            "source_record_id": f"{self.series}:{self.day.isoformat()}",
            "freshness": "end_of_day",
            "quality_score": 1.0,
            "research_only": True,
            "metadata_json": {"hub": "HH", "tenor": "spot", "commodity": "natural_gas"},
        }


def resolve_eia_key(environ: dict[str, str] | None = None) -> str | None:
    """The EIA key: ``EIA_API_KEY``, else the encrypted store; ``None`` when neither.

    With an explicit ``environ`` only that mapping is read (no store), as tests expect.
    """

    from eurogas_nexus.security.provider_credentials import resolve_provider_credential

    resolved = resolve_provider_credential("EIA", environ)
    return resolved.value if resolved else None


def request_url(api_key: str, start: date, series: str = HENRY_HUB_SPOT_SERIES) -> str:
    """The v2 query for one daily series from ``start``. The URL carries the key."""

    query = urlencode(
        [
            ("api_key", api_key),
            ("frequency", "daily"),
            ("data[0]", "value"),
            ("facets[series][]", series),
            ("start", start.isoformat()),
            ("sort[0][column]", "period"),
            ("sort[0][direction]", "asc"),
            ("length", "5000"),
        ]
    )
    return f"{EIA_API}?{query}"


def parse_prices(payload: bytes | str, series: str = HENRY_HUB_SPOT_SERIES) -> list[EiaPrice]:
    """Daily prices for ``series`` from a v2 response; empty values are skipped."""

    try:
        document = json.loads(payload)
        rows = document["response"]["data"]
    except (ValueError, KeyError, TypeError) as exc:
        raise EiaParseError("not an EIA v2 data response") from exc
    prices = []
    for row in rows:
        if row.get("series") not in (None, series) or row.get("value") in (None, ""):
            continue
        try:
            day = date.fromisoformat(str(row["period"])[:10])
            value = float(row["value"])
        except (KeyError, ValueError) as exc:
            raise EiaParseError(f"bad row {row!r}") from exc
        unit = str(row.get("units") or "$/MMBTU").upper().replace("$", "USD")
        prices.append(EiaPrice(series, day, value, "USD/MMBtu" if "MMBTU" in unit else unit))
    return prices


@dataclass(frozen=True)
class EiaFundamentalPoint:
    """One EIA natural-gas fundamental point (weekly working gas storage or US LNG exports)."""

    series: str
    period: str  # YYYY-MM-DD (weekly storage) or YYYY-MM (monthly LNG exports)
    value: float
    unit: str


def storage_request_url(
    api_key: str, start: date, series: str = WEEKLY_STORAGE_SERIES
) -> str:
    """EIA v2 weekly Lower-48 working gas in underground storage (BCF)."""

    query = urlencode(
        [
            ("api_key", api_key),
            ("frequency", "weekly"),
            ("data[0]", "value"),
            ("facets[series][]", series),
            ("start", start.isoformat()),
            ("sort[0][column]", "period"),
            ("sort[0][direction]", "asc"),
            ("length", "1000"),
        ]
    )
    return f"{EIA_STORAGE_API}?{query}"


def lng_exports_request_url(
    api_key: str, start: date, series: str = US_LNG_EXPORTS_SERIES
) -> str:
    """EIA v2 US liquefied natural gas exports (MMCF)."""

    query = urlencode(
        [
            ("api_key", api_key),
            ("frequency", "monthly"),
            ("data[0]", "value"),
            ("facets[series][]", series),
            ("start", f"{start.year:04d}-{start.month:02d}"),
            ("sort[0][column]", "period"),
            ("sort[0][direction]", "asc"),
            ("length", "1000"),
        ]
    )
    return f"{EIA_LNG_EXPORTS_API}?{query}"


def parse_fundamental_series(
    payload: bytes | str,
    *,
    series: str,
    default_unit: str = "BCF",
) -> list[EiaFundamentalPoint]:
    """Parse EIA v2 weekly storage or monthly LNG export rows."""

    try:
        document = json.loads(payload)
        rows = document["response"]["data"]
    except (ValueError, KeyError, TypeError) as exc:
        raise EiaParseError("not an EIA v2 fundamental response") from exc
    out: list[EiaFundamentalPoint] = []
    for row in rows:
        if row.get("series") not in (None, series) or row.get("value") in (None, ""):
            continue
        try:
            period = str(row["period"]).strip()
            value = float(row["value"])
        except (KeyError, ValueError) as exc:
            raise EiaParseError(f"bad fundamental row {row!r}") from exc
        unit = str(row.get("units") or default_unit).strip()
        out.append(EiaFundamentalPoint(series=series, period=period, value=value, unit=unit))
    return out
