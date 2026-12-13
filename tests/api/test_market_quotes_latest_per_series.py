"""``GET /api/market/quotes?latest_per_series=true``: the board's read.

The default read is the newest raw rows; a hub that ticks densely fills a bounded page and
crowds every other hub off the price board (rule 19: the board must show what is connected).
The opt-in read returns the newest quote of each series (hub, product, delivery window,
source) with the same authorisation, entitlement filter and row shape, and says in
``meta`` when more series follow. Without the parameter nothing changes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import MarketQuoteRecord

NOW = datetime.now(UTC).replace(microsecond=0)
DAY = NOW.replace(hour=5, minute=0, second=0) + timedelta(days=1)


def _row(quote_id: str, *, hub: str, age_s: int, product: str = "day-ahead",
         source: str = "EEX_Sim", start: datetime = DAY) -> MarketQuoteRecord:
    seen = NOW - timedelta(seconds=age_s)
    return MarketQuoteRecord(
        quote_id=quote_id, source_system=source, venue="test",
        instrument_id=f"{source}-{hub}-{product}", hub=hub, product=product,
        delivery_start_utc=start, delivery_end_utc=start + timedelta(days=1),
        bid_price=40.0, ask_price=40.1, last_price=40.05, currency="EUR", unit="MWh",
        observed_at_utc=seen, received_at_utc=seen, source_reference="test",
        freshness="simulated", quality_score=0.0, simulated=True,
    )


@pytest.fixture
def store(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'latest.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    return engine


def _dense_ttf_and_quiet_hubs(engine, dense: int = 12) -> None:
    rows = [_row(f"ttf-{i}", hub="TTF", age_s=1 + i) for i in range(dense)]
    rows += [
        _row("nbp-da", hub="NBP", age_s=600),
        _row("the-da", hub="THE", age_s=900),
        _row("pvb-wd", hub="PVB", age_s=1200, product="within-day"),
        _row("ttf-ma", hub="TTF", age_s=3000, product="month-ahead",
             start=DAY.replace(day=1) + timedelta(days=32)),
    ]
    with Session(engine) as session:
        session.add_all(rows)
        session.commit()


def test_default_read_is_unchanged_and_a_dense_hub_crowds_the_page(store):
    _dense_ttf_and_quiet_hubs(store)
    body = TestClient(create_app()).get("/api/market/quotes", params={"limit": 5}).json()
    assert [row["quote_id"] for row in body["data"]] == [f"ttf-{i}" for i in range(5)]
    assert "latest_per_series" not in body["meta"]
    assert body["meta"]["continuation"]["has_more"] is True


def test_latest_per_series_keeps_every_series_under_a_dense_hub(store):
    _dense_ttf_and_quiet_hubs(store)
    body = TestClient(create_app()).get(
        "/api/market/quotes", params={"limit": 5, "latest_per_series": "true"}
    ).json()
    ids = [row["quote_id"] for row in body["data"]]
    # One row per series, the newest of each, newest first.
    assert ids == ["ttf-0", "nbp-da", "the-da", "pvb-wd", "ttf-ma"]
    assert body["meta"]["continuation"]["has_more"] is False
    assert body["meta"]["latest_per_series"]["series_key"] == [
        "hub", "product", "delivery_start_utc", "delivery_end_utc", "source_system"
    ]
    assert body["meta"]["latest_per_series"]["window_from_utc"]
    # The same row shape as the default read (annotations included).
    assert {"as_of_utc", "freshness_state", "close_price"} <= set(body["data"][0])


def test_latest_per_series_states_when_the_cap_cut_it_and_pages_on(store):
    _dense_ttf_and_quiet_hubs(store)
    client = TestClient(create_app())
    first = client.get(
        "/api/market/quotes", params={"limit": 2, "latest_per_series": "true"}
    ).json()
    assert [row["quote_id"] for row in first["data"]] == ["ttf-0", "nbp-da"]
    more = first["meta"]["continuation"]
    assert more["has_more"] is True and more["cursor"]
    second = client.get(
        "/api/market/quotes",
        params={"limit": 2, "latest_per_series": "true", "cursor": more["cursor"]},
    ).json()
    assert [row["quote_id"] for row in second["data"]] == ["the-da", "pvb-wd"]
    # A cursor of one read is refused by the other (the filter digest names the parameter).
    plain = client.get("/api/market/quotes", params={"limit": 2, "cursor": more["cursor"]})
    assert plain.status_code == 400


def test_series_differ_by_source_and_delivery_and_filters_still_apply(store):
    with Session(store) as session:
        session.add_all([
            _row("eex-old", hub="TTF", age_s=100),
            _row("eex-new", hub="TTF", age_s=10),
            _row("ice", hub="TTF", age_s=50, source="ICE_Sim"),
            _row("next-day", hub="TTF", age_s=60, start=DAY + timedelta(days=1)),
            _row("nbp", hub="NBP", age_s=70),
        ])
        session.commit()
    client = TestClient(create_app())
    rows = client.get("/api/market/quotes", params={"latest_per_series": "true"}).json()["data"]
    assert sorted(row["quote_id"] for row in rows) == ["eex-new", "ice", "nbp", "next-day"]
    ttf = client.get(
        "/api/market/quotes", params={"latest_per_series": "true", "hub": "TTF"}
    ).json()["data"]
    assert sorted(row["quote_id"] for row in ttf) == ["eex-new", "ice", "next-day"]


def test_a_series_older_than_the_window_is_not_shown(store):
    with Session(store) as session:
        session.add_all([_row("fresh", hub="TTF", age_s=10),
                         _row("ancient", hub="NBP", age_s=30 * 86_400)])
        session.commit()
    rows = TestClient(create_app()).get(
        "/api/market/quotes", params={"latest_per_series": "true"}
    ).json()["data"]
    assert [row["quote_id"] for row in rows] == ["fresh"]


def test_entitlement_is_applied_to_the_latest_rows_as_to_the_default_read(store):
    from eurogas_nexus.db.repositories.identity import (
        create_identity_api_key,
        create_identity_principal,
    )

    with Session(store) as session:
        session.add_all([
            _row("eex", hub="TTF", age_s=30),
            _row("ice", hub="NBP", age_s=5, source="ICE_OCM_Sim"),
        ])
        principal = create_identity_principal(
            session, name="p-eex", display_name="p", role="ANALYST", data_scopes=["EEX"]
        )
        _, bearer = create_identity_api_key(session, principal.principal_id, scopes=["*"])
        session.commit()
    client = TestClient(
        create_app(),
        headers={"X-Eurogas-Api-Key": "test-public-api-token", "X-Eurogas-Identity": bearer},
    )
    plain = client.get("/api/market/quotes").json()["data"]
    latest = client.get("/api/market/quotes", params={"latest_per_series": "true"}).json()["data"]
    assert {row["source_system"] for row in plain} == {"EEX_Sim"}
    assert {row["source_system"] for row in latest} == {"EEX_Sim"}
    # No credential: the surface answers as it does without the parameter.
    anonymous = TestClient(create_app(), headers={"X-Eurogas-Api-Key": "test-public-api-token"})
    assert (
        anonymous.get("/api/market/quotes", params={"latest_per_series": "true"}).status_code
        == anonymous.get("/api/market/quotes").status_code
    )


def test_paged_walk_keeps_the_page_one_lookback_floor(store):
    """The cutoff is fixed on page one: a stale newest quote must not widen later pages."""

    from eurogas_nexus.core.keyset_paging import decode_cursor

    day = 86_400
    with Session(store) as session:
        session.add_all([
            # Newest quote is 6 days old; page one's floor is now - 7d.
            _row("a-new", hub="TTF", age_s=6 * day),
            _row("b-mid", hub="NBP", age_s=6 * day + 60),
            # 10 days old: inside anchor - 7d (13 days) but outside now - 7d.
            _row("c-old", hub="THE", age_s=10 * day),
        ])
        session.commit()
    client = TestClient(create_app())
    params = {"limit": 1, "latest_per_series": "true"}
    first = client.get("/api/market/quotes", params=params).json()
    floor = first["meta"]["latest_per_series"]["window_from_utc"]
    seen = [row["quote_id"] for row in first["data"]]
    cursor = first["meta"]["continuation"]["cursor"]
    assert cursor
    while cursor:
        page = client.get("/api/market/quotes", params={**params, "cursor": cursor}).json()
        assert page["meta"]["latest_per_series"]["window_from_utc"] == floor
        seen += [row["quote_id"] for row in page["data"]]
        cursor = page["meta"]["continuation"]["cursor"]
    assert seen == ["a-new", "b-mid"]

    # A cursor issued before the floor was carried still pages (no 500).
    import base64
    import json

    first_cursor = first["meta"]["continuation"]["cursor"]
    payload = json.loads(base64.urlsafe_b64decode(first_cursor + "=" * (-len(first_cursor) % 4)))
    assert decode_cursor(first_cursor, {
        "hub": "", "product": "", "source_system": "", "latest_per_series": "1",
        "from_utc": "", "to_utc": "",
    }).since is not None
    payload.pop("s")
    legacy = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    assert client.get("/api/market/quotes", params={**params, "cursor": legacy}).status_code == 200
