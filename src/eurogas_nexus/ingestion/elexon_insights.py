"""Great Britain power from the Elexon Insights Solution (BMRS), the GB market's own data.

ENTSO-E no longer carries Great Britain (the first live run on 2026-11-12 returned nothing
for the GB zone), so the gas-for-power view had no GB side. Elexon publishes the GB
system's half-hourly data openly, without a key:

- ``FUELHH``: generation by fuel. CCGT and OCGT together are gas-fired generation; ``WIND``
  is transmission-metered wind, onshore and offshore together.
- demand outturn: ``INDO``, initial national demand outturn.
- ``MID``: the market index price (APX), a volume-weighted within-day reference. It is not
  the day-ahead auction price and is stored under its own metric so nothing mistakes it.

Rows are :class:`PowerObservation` for zone ``GB`` with source ``elexon``, stored beside the
ENTSO-E zones. Solar is not in ``FUELHH`` (it is embedded generation); it is left absent,
never zero. Parsing is pure; :func:`fetch_json` is the only network call.

Licence: BMRS data is published under the BMRS Data Licence, which permits reuse including
commercial use with the attribution "Contains BMRS data © Elexon Limited copyright and
database right". See ``docs/legal/``.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

from eurogas_nexus.ingestion.entsoe_transparency import PowerObservation

ELEXON_API_URL = "https://data.elexon.co.uk/bmrs/api/v1"
ZONE = "GB"
SOURCE = "elexon"
ATTRIBUTION = "Contains BMRS data © Elexon Limited copyright and database right"
SETTLEMENT_PERIOD = timedelta(minutes=30)
#: FUELHH fuel types that are gas-fired generation.
GAS_FUELS = frozenset({"CCGT", "OCGT"})
MARKET_INDEX_PROVIDER = "APXMIDP"


class ElexonParseError(ValueError):
    """A response that is not the documented shape."""


def _instant(value: object) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ElexonParseError(f"not a timestamp: {value!r}") from exc
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _rows(payload: Any) -> list[dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(data, list):
        raise ElexonParseError("expected a list of rows")
    return [row for row in data if isinstance(row, dict)]


def _observation(metric: str, start: datetime, value: float, unit: str, published: datetime,
                 reference: str) -> PowerObservation:
    return PowerObservation(
        zone=ZONE,
        metric=metric,
        period_start_utc=start,
        period_end_utc=start + SETTLEMENT_PERIOD,
        value=float(value),
        unit=unit,
        published_at_utc=published,
        source_reference=reference,
        source=SOURCE,
    )


def parse_generation(payload: Any, *, reference: str = "elexon:FUELHH") -> list[PowerObservation]:
    """``FUELHH`` rows as gas and wind generation per settlement period (MW)."""

    gas: dict[datetime, float] = defaultdict(float)
    published: dict[datetime, datetime] = {}
    observations = []
    for row in _rows(payload):
        fuel, value = str(row.get("fuelType") or ""), row.get("generation")
        if value is None or "startTime" not in row:
            continue
        start = _instant(row["startTime"])
        stamp = _instant(row.get("publishTime") or row["startTime"])
        if fuel in GAS_FUELS:
            gas[start] += float(value)
            published[start] = max(published.get(start, stamp), stamp)
        elif fuel == "WIND":
            observations.append(
                _observation("wind_generation", start, value, "MW", stamp, reference)
            )
    observations += [
        _observation("gas_generation", start, total, "MW", published[start], reference)
        for start, total in gas.items()
    ]
    return sorted(observations, key=lambda item: (item.metric, item.period_start_utc))


def parse_demand(payload: Any, *, reference: str = "elexon:INDO") -> list[PowerObservation]:
    """Initial national demand outturn per settlement period (MW)."""

    return [
        _observation(
            "load_actual",
            _instant(row["startTime"]),
            row["initialDemandOutturn"],
            "MW",
            _instant(row.get("publishTime") or row["startTime"]),
            reference,
        )
        for row in _rows(payload)
        if row.get("initialDemandOutturn") is not None and "startTime" in row
    ]


def parse_market_index(payload: Any, *, reference: str = "elexon:MID") -> list[PowerObservation]:
    """The APX market index price per settlement period (GBP/MWh), where it traded."""

    observations = []
    for row in _rows(payload):
        if row.get("dataProvider") != MARKET_INDEX_PROVIDER or row.get("price") is None:
            continue
        if not float(row.get("volume") or 0.0):
            continue  # no trades in the period: the published price of 0 is not a price
        start = _instant(row["startTime"])
        # The index for a period is known once the period has traded.
        observations.append(
            _observation("market_index_price", start, row["price"], "GBP/MWh",
                         start + SETTLEMENT_PERIOD, reference)
        )
    return observations


def request_urls(first: date, last: date) -> dict[str, str]:
    """The three reads for settlement dates ``first`` to ``last`` inclusive."""

    def url(path: str, **params: str) -> str:
        return f"{ELEXON_API_URL}{path}?{urllib.parse.urlencode({**params, 'format': 'json'})}"

    day_from, day_to = first.isoformat(), last.isoformat()
    return {
        "generation": url("/datasets/FUELHH", settlementDateFrom=day_from,
                          settlementDateTo=day_to),
        "demand": url("/demand/outturn", settlementDateFrom=day_from, settlementDateTo=day_to),
        "market_index": url(
            "/balancing/pricing/market-index",
            **{
                "from": f"{day_from}T00:00Z",
                "to": f"{(last + timedelta(days=1)).isoformat()}T00:00Z",
                "dataProviders": MARKET_INDEX_PROVIDER,
            },
        ),
    }


PARSERS = {
    "generation": parse_generation,
    "demand": parse_demand,
    "market_index": parse_market_index,
}


_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_MAX_FETCH_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = 1.0
_MAX_RETRY_DELAY_SECONDS = 30.0


def _retry_delay_seconds(headers: Any, attempt: int, backoff_seconds: float) -> float:
    raw = (headers.get("Retry-After") or "").strip() if headers is not None else ""
    if raw.isdigit():
        return min(float(raw), _MAX_RETRY_DELAY_SECONDS)
    if raw:
        try:
            target = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            target = None
        if target is not None:
            if target.tzinfo is None:
                target = target.replace(tzinfo=UTC)
            delta = (target - datetime.now(UTC)).total_seconds()
            if delta > 0:
                return min(delta, _MAX_RETRY_DELAY_SECONDS)
    return min(backoff_seconds * (2 ** (attempt - 1)), _MAX_RETRY_DELAY_SECONDS)


def fetch_json(
    url: str,
    *,
    timeout: float = 45.0,
    max_attempts: int = _MAX_FETCH_ATTEMPTS,
    backoff_seconds: float = _RETRY_BACKOFF_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> Any:
    """Fetch one public Elexon response with bounded retry on transient failures."""

    request = urllib.request.Request(  # noqa: S310 - fixed https host above
        url, headers={"Accept": "application/json", "User-Agent": "EurogasNexus elexon"}
    )
    attempts = max(1, max_attempts)
    for attempt in range(1, attempts + 1):
        try:
            with opener(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code in _RETRYABLE_STATUS_CODES and attempt < attempts:
                sleep(_retry_delay_seconds(exc.headers, attempt, backoff_seconds))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            if attempt < attempts:
                sleep(_retry_delay_seconds(None, attempt, backoff_seconds))
                continue
            raise
    raise RuntimeError("unreachable")
