"""POST /api/lng/cargo-hypothetical end to end: the question's cargo priced, permissions held.

Synthetic figures: the firm's TTF marks for this month and next, the firm's terms for Gate and
an ECB rate. A cargo arriving tomorrow with no quote of its own for the gas days is priced from
the month the gas days are in (the firm's mark), and the answer says so.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import FxObservationRecord, LngTerminalTermsRecord
from eurogas_nexus.db.repositories import identity as identity_repository
from eurogas_nexus.db.repositories.commercial_assumptions import put_firm_marks
from eurogas_nexus.domain.valuation.firm_marks import validate_firm_mark
from eurogas_nexus.security import rate_limit as rate_limit_module

PUBLIC_TOKEN = "test-public-api-token"
PATH = "/api/lng/cargo-hypothetical"


def _month(offset: int) -> str:
    today = datetime.now(UTC).date()
    index = today.year * 12 + today.month - 1 + offset
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


@pytest.fixture
def client(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'hypo.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", PUBLIC_TOKEN)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    rate_limit_module._WINDOWS.clear()
    now = datetime.now(UTC)
    headers = {}
    with Session(engine) as db:
        for name, role in (("viewer", "VIEWER"), ("analyst", "ANALYST"), ("admin", "ADMIN")):
            row = identity_repository.create_identity_principal(
                db, name=name, display_name=name, role=role, data_scopes=["*"]
            )
            _key, bearer = identity_repository.create_identity_api_key(db, row.principal_id)
            headers[name] = {"X-Eurogas-Api-Key": PUBLIC_TOKEN, "X-Eurogas-Identity": bearer}
        put_firm_marks(
            db,
            [validate_firm_mark("TTF", _month(offset), "30.00", "EUR/MWh") for offset in (0, 1)],
            actor="trader",
            now_utc=now - timedelta(hours=1),
        )
        db.add(
            FxObservationRecord(
                observation_id="ecb-usd", pair="EURUSD", base_currency="EUR",
                quote_currency="USD", rate=1.16, rate_type="reference",
                value_date=(now.date() - timedelta(days=1)).isoformat(),
                observed_at_utc=now - timedelta(hours=20), source_system="ECB",
                source_reference="ecb", freshness="daily", research_only=True,
            )
        )
        db.add(
            LngTerminalTermsRecord(
                terminal_id="gate", name="Gate", country="NL", hub="TTF",
                regas_tariff_per_mwh=0.95, entry_tariff_per_mwh=0.45, fuel_retention_pct=0.5,
                source_note="our terminal agreement (synthetic)", updated_by="desk",
                updated_at_utc=now,
            )
        )
        db.commit()
    return TestClient(create_app(Settings(api_profile="release"))), headers


BODY = {
    "delivery_term": "DES",
    "volume": 140,
    "volume_multiplier": "thousand",
    "volume_unit": "m3",
    "arrival": "tomorrow",
    "region": "NWE",
}


def test_a_des_cargo_tomorrow_at_nwe_is_priced_and_states_its_hand_entries(client):
    http, headers = client
    response = http.post(PATH, json=BODY, headers=headers["viewer"])
    assert response.status_code == 200, response.text
    payload = response.json()
    data = payload["data"]
    best = data["rows"][0]
    assert best["terminal_id"] == "gate" and best["rank"] == 1
    assert data["headline"]["state"] == "priced"
    segments = best["send_out"]["pricing"]["segments"]
    # No quote of the gas day's own or strip: the month that delivers it, the firm's mark.
    assert {s["basis"] for s in segments} == {"month"}
    assert segments[0]["input_class"] == "firm_mark"
    netback = (30.0 - 0.45) * (1 - 0.005) - 0.95
    assert best["break_even"]["native"]["value"] == pytest.approx(netback, abs=0.05)
    assert best["break_even"]["usd_mmbtu"]["unit"] == "USD/MMBtu"
    # The hand-entered figures are stated (AGENTS.md rule 19).
    stated = {item["name"] for item in payload["meta"]["manual_inputs"]}
    assert "volume" in stated
    priced = http.post(
        PATH, json={**BODY, "price": {"mode": "fixed", "value": 25.0}}, headers=headers["viewer"]
    ).json()["data"]
    assert priced["rows"][0]["margin"]["per_mwh"] == pytest.approx(netback - 25.0, abs=0.05)


def test_each_row_carries_the_what_if_change_the_client_forwards_as_it_is(client):
    http, headers = client
    body = {**BODY, "price": {"mode": "fixed", "value": 25.0}}
    data = http.post(PATH, json=body, headers=headers["viewer"]).json()["data"]
    best = data["rows"][0]
    assert best["what_if_change"] == {
        "kind": "add_cargo",
        "at": "gate",
        "energy_mwh": data["request"]["energy_mwh"],
        "arrival_day": data["request"]["arrival"]["gas_day"],
        "send_out_mwh_per_day": best["send_out"]["rate_mwh_per_day"],
        "price_terms": {"schema": "price-terms/v1", "basis": "fixed", "unit": "EUR/MWh",
                        "fixed_price": 25.0},
    }
    assert best["what_if_notes"] == []


def test_the_change_is_checked_against_what_the_whole_book_offers(client, monkeypatch):
    from eurogas_nexus.application import whole_book_what_if

    http, headers = client
    offered = {"terminals": [{"id": "demo-gate", "label": "Rotterdam terminal", "hub": "TTF"}],
               "hubs": ["NBP"]}
    monkeypatch.setattr(whole_book_what_if, "cargo_choices", lambda _s, **_k: offered)
    data = http.post(PATH, json=BODY, headers=headers["viewer"]).json()["data"]
    gate = data["rows"][0]
    # The book has no TTF market and no record of Gate: nothing the what-if would refuse is built.
    assert gate["what_if_change"] is None and gate["what_if_at"] is None
    assert [n["key"] for n in gate["what_if_notes"]] == ["no_market"]
    assert data["what_if_pick"] is None
    offered["hubs"] = ["TTF"]
    data = http.post(PATH, json=BODY, headers=headers["viewer"]).json()["data"]
    gate = data["rows"][0]
    assert gate["what_if_change"]["at"] == "TTF" and gate["what_if_at"]["kind"] == "hub"
    assert data["what_if_pick"]["terminal_id"] == "gate" and data["what_if_pick"]["is_top"]


def test_refusals_and_permissions(client):
    http, headers = client
    past = http.post(PATH, json={**BODY, "arrival": "2020-01-01"}, headers=headers["viewer"])
    assert past.status_code == 422
    assert past.json()["detail"]["code"] == "arrival_in_the_past"
    region = http.post(PATH, json={**BODY, "region": "MARS"}, headers=headers["viewer"])
    assert region.status_code == 422 and region.json()["detail"]["code"] == "unknown_region"
    bad = http.post(PATH, json={**BODY, "arrival": "soon"}, headers=headers["viewer"])
    assert bad.status_code == 422
    # Commercial data: platform administration alone may not read it; no credential, no answer.
    assert http.post(PATH, json=BODY, headers=headers["admin"]).status_code == 403
    assert http.post(PATH, json=BODY).status_code in {401, 403}


def test_open_as_report_stores_the_same_answer_as_a_report(client):
    http, headers = client
    question = "If I have a DES cargo 140,000 m3 arriving tomorrow at NWE, how should I price it?"
    response = http.post(
        "/api/reports/market",
        json={"kind": "ask", "audience": "internal", "question": question,
              "sections": ["cargo_hypothetical"], "cargo": BODY, "use_model": False},
        headers=headers["analyst"],
    )
    assert response.status_code == 200, response.text
    report_id = response.json()["data"]["report_id"]
    html = http.get(f"/api/reports/market/{report_id}/html", headers=headers["analyst"]).text
    assert "Hypothetical cargo" in html
    assert "Gate" in html and "break-even" in html.lower()
    assert "Send-out gas days and the product that priced them" in html
    # The plan keeps the cargo it priced, so the report can be reopened as it was.
    meta = http.get(f"/api/reports/market/{report_id}", headers=headers["analyst"]).json()
    assert meta["data"]["report_id"] == report_id
    # A cargo the bar never sent is refused, and the section is never proposed without one.
    bad = http.post(
        "/api/reports/market",
        json={"kind": "ask", "question": question, "sections": ["cargo_hypothetical"],
              "use_model": False},
        headers=headers["analyst"],
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "cargo_section_needs_cargo"
    invalid = http.post(
        "/api/reports/market",
        json={"kind": "ask", "question": question, "sections": ["cargo_hypothetical"],
              "cargo": {**BODY, "volume_unit": "barrels"}, "use_model": False},
        headers=headers["analyst"],
    )
    assert invalid.status_code == 422 and invalid.json()["detail"]["code"] == "cargo_invalid"


def test_a_window_an_origin_and_the_where_answer_travel_the_route(client):
    http, headers = client
    body = {**BODY, "region": "ALL", "arrival": "+3", "arrival_window_days": 7,
            "origin": "United States"}
    response = http.post(PATH, json=body, headers=headers["viewer"])
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    window = data["window"]
    assert window["days"] == 7 and window["priced_at"] == "first_mid_last"
    assert data["request"]["region"]["code"] == "ALL"
    assert data["where"]["terminal_id"] == "gate"
    assert data["request"]["origin"]["stated"] == "United States"
    assert data["choices"]["max_window_days"] == 31
    too_long = http.post(PATH, json={**BODY, "arrival_window_days": 400}, headers=headers["viewer"])
    assert too_long.status_code == 422
    capped = http.post(PATH, json={**BODY, "arrival_window_days": 60}, headers=headers["viewer"])
    assert capped.json()["data"]["window"]["capped"] is True
