"""GIE AGSI+/ALSI facility listing: per-facility identity (EIC, name, country, operator).

``https://agsi.gie.eu/api/about?show=listing`` and the ALSI equivalent answer with the
registered GIE key (``x-key``, the key ``src-gie`` already uses): a list of operators
(company name, short name, EIC, country), each with its facilities (name, GIE type code, EIC,
country, operational start and end dates). Live on 2026-11-16: 128 storage and 41 LNG
facility rows, 159 distinct EICs. The listing carries **no coordinates**, so it gives
identity, not a position. GIE's terms: reuse with GIE credited (``docs/legal``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

LISTING_URLS = {
    "storage": "https://agsi.gie.eu/api/about?show=listing",
    "lng": "https://alsi.gie.eu/api/about?show=listing",
}
MAX_LISTING_BYTES = 2 * 1024 * 1024


class GieListingError(RuntimeError):
    """A stable, operator-safe failure (never carries the key or a response body)."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class GieFacility:
    eic: str
    name: str
    country: str
    kind: str  # storage | lng
    gie_type: str  # GIE's code: ASF, DSR, ASR, GRP, SRC (storage); LAND, FSRU (LNG)
    operator_name: str
    operator_eic: str
    operational_end_date: str | None

    def metadata(self) -> dict[str, Any]:
        return {
            "source_system": "GIE",
            "eic": self.eic,
            "name": self.name,
            "country": self.country,
            "kind": self.kind,
            "gie_type": self.gie_type,
            "operator_name": self.operator_name,
            "operator_eic": self.operator_eic,
            "operational_end_date": self.operational_end_date,
            # GIE publishes no coordinates; a position comes only from an accepted source.
            "position": None,
        }


def parse_listing(payload: Any, kind: str) -> list[GieFacility]:
    """Facilities of one listing response; raises ``GieListingError`` on a wrong shape."""

    if kind not in LISTING_URLS:
        raise ValueError(f"unknown listing kind {kind!r}")
    if not isinstance(payload, list):
        raise GieListingError("gie_listing_malformed", "the listing is not a list")
    facilities = []
    for company in payload:
        if not isinstance(company, Mapping):
            continue
        for item in company.get("facilities") or []:
            if not isinstance(item, Mapping):
                continue
            eic = str(item.get("eic") or "").strip().upper()
            name = str(item.get("name") or "").strip()
            if not eic or not name:
                continue
            facilities.append(
                GieFacility(
                    eic=eic,
                    name=name,
                    country=str(item.get("country") or company.get("country") or "").upper(),
                    kind=kind,
                    gie_type=str(item.get("type") or ""),
                    operator_name=str(company.get("name") or "").strip(),
                    operator_eic=str(company.get("eic") or "").strip().upper(),
                    operational_end_date=item.get("operational_end_date") or None,
                )
            )
    return facilities


def one_per_eic(facilities: Iterable[GieFacility]) -> tuple[list[GieFacility], list[str]]:
    """One facility per EIC, and the EICs GIE lists more than once.

    GIE lists a few EICs twice (live: 8 of 159), typically a facility's current row beside a
    row closed by ``operational_end_date``. The open row wins; between two open (or two
    closed) rows the first listed is kept and the EIC is reported.
    """

    chosen: dict[str, GieFacility] = {}
    repeated: list[str] = []
    for facility in facilities:
        held = chosen.get(facility.eic)
        if held is None:
            chosen[facility.eic] = facility
            continue
        repeated.append(facility.eic)
        if held.operational_end_date and not facility.operational_end_date:
            chosen[facility.eic] = facility
    return list(chosen.values()), sorted(set(repeated))


_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_MAX_FETCH_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = 1.0
_MAX_RETRY_DELAY_SECONDS = 30.0


def _retry_delay_seconds(headers: Any, attempt: int, backoff_seconds: float) -> float:
    raw = (headers.get("retry-after") or "").strip() if headers is not None else ""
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


def http_listing_getter(
    api_key: str,
    *,
    timeout: float = 60.0,
    max_attempts: int = _MAX_FETCH_ATTEMPTS,
    backoff_seconds: float = _RETRY_BACKOFF_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    transport: Any = None,
):
    """A bounded reader for the two fixed listing URLs; the key goes only in ``x-key``."""

    import json

    import httpx

    from eurogas_nexus.core.outbound_http import client_options

    client_kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": False,
        "trust_env": False,
        # A supplied transport (tests) is used as given: a proxy option would route around it.
        **(client_options(LISTING_URLS["storage"]) if transport is None else {}),
    }
    if transport is not None:
        client_kwargs["transport"] = transport
    client = httpx.Client(**client_kwargs)
    attempts = max(1, max_attempts)

    def get(kind: str) -> Any:
        response: httpx.Response | None = None
        for attempt in range(1, attempts + 1):
            try:
                response = client.get(
                    LISTING_URLS[kind], headers={"x-key": api_key, "Accept": "application/json"}
                )
            except httpx.HTTPError:
                if attempt < attempts:
                    sleep(_retry_delay_seconds(None, attempt, backoff_seconds))
                    continue
                raise GieListingError("gie_listing_unreachable", "no answer") from None
            if response.status_code in _RETRYABLE_STATUS_CODES and attempt < attempts:
                sleep(_retry_delay_seconds(response.headers, attempt, backoff_seconds))
                continue
            break
        assert response is not None
        if response.status_code != 200:
            raise GieListingError("gie_listing_http_status", f"HTTP {response.status_code}")
        if len(response.content) > MAX_LISTING_BYTES:
            raise GieListingError("gie_listing_too_large", "listing larger than the bound")
        try:
            return json.loads(response.content)
        except ValueError:
            raise GieListingError("gie_listing_malformed", "the listing is not JSON") from None

    get.close = client.close  # type: ignore[attr-defined]
    return get
