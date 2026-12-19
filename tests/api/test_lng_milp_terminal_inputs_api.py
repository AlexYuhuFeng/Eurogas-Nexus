"""GET /api/lng/milp/terminal-inputs and the hand-entered echo of POST /api/lng/milp/optimize.

The panel pre-fills its terminals from what the product holds and says which inputs the trader
typed (AGENTS.md rule 19). Every name and figure below is invented.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import LngTerminalTermsRecord, ReferenceNode
from eurogas_nexus.db.repositories import identity as identity_repository
from eurogas_nexus.db.repositories.commercial_assumptions import put_firm_marks
from eurogas_nexus.domain.valuation.firm_marks import validate_firm_mark
from eurogas_nexus.security import rate_limit as rate_limit_module
from tests.support.ecmwf_sea import seed_terminals, store_run

PUBLIC_TOKEN = "test-public-api-token"
INPUTS = "/api/lng/milp/terminal-inputs"
OPTIMIZE = "/api/lng/milp/optimize"
FIELDS = {
    "hub_price_eur_mwh",
    "regas_tariff_eur_mwh",
    "tank_capacity_mwh",
    "initial_tank_mwh",
    "max_sendout_mwh_per_day",
    "berth_turnaround_days",
    "available_arrival_days",
}
AS_OF = "2026-12-18T09:00:00Z"


@pytest.fixture
def client(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'milp.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", PUBLIC_TOKEN)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    rate_limit_module._WINDOWS.clear()
    now = datetime.now(UTC)
    month = (now + timedelta(days=14)).strftime("%Y-%m")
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
            [validate_firm_mark("TTF", month, "30.00", "EUR/MWh")],
            actor="trader",
            now_utc=now - timedelta(hours=1),
        )
        db.add(
            LngTerminalTermsRecord(
                terminal_id="gate-terminal", name="Gate (synthetic)", country="NL", hub="TTF",
                regas_tariff_per_mwh=0.95, source_note="our terminal agreement (synthetic)",
                updated_by="desk", updated_at_utc=now,
            )
        )
        db.add(
            ReferenceNode(
                id="entsog-lng-00027", name="Gate entry (synthetic)", node_type="lng",
                country="NL", lat=51.894, lon=3.8548, source_system="ENTSOG",
                source_record_id="LNG-00027", data_quality="published",
            )
        )
        seed_terminals(db, {"gate-terminal": (51.894, 3.8548)})
        store_run(
            db, run_date=date(2026, 12, 18), cycle=0, steps=list(range(0, 241, 6)),
            wind=lambda _k, step: (16.0 if step == 60 else 5.0, 0.0),  # a 31 kn step on day 2
            wave=lambda _k, _step: 1.0, receipt=datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
            points={"gate-terminal": (51.894, 3.8548)},
        )
        # The terminal's own rules, as the firm recorded and a second person reviewed them
        # (invented values, an invented document).
        from eurogas_nexus.application import lng_terminal_marine_rules as marine

        stored = marine.record_rules(
            db, "gate-terminal",
            {"window_kind": "none_stated", "slot_days": 1.2, "wind_limit_kn": 25.0,
             "document_title": "Invented access code (synthetic)",
             "document_url": "https://example.invalid/code.pdf", "review_due_on": date(2027, 6, 1)},
            actor="enterer", now_utc=datetime(2026, 12, 1, tzinfo=UTC),
        )
        marine.review_rules(
            db, stored["rule_id"], reviewer="reviewer", now_utc=datetime(2026, 12, 2, tzinfo=UTC)
        )
        db.commit()
    return TestClient(create_app(Settings(api_profile="release"))), headers


def test_the_terminals_come_with_every_input_and_its_provenance(client):
    http, headers = client
    response = http.get(INPUTS, headers=headers["viewer"])
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["arrival_month"] == (datetime.now(UTC) + timedelta(days=14)).strftime("%Y-%m")
    terminals = {t["terminal_id"]: t for t in data["terminals"]}
    gate = terminals["gate-terminal"]
    assert {k: gate[k] for k in ("name", "hub", "country")} == {
        "name": "Gate (synthetic)", "hub": "TTF", "country": "NL",
    }
    assert set(gate["inputs"]) == FIELDS
    for field in gate["inputs"].values():
        assert set(field) == {"value", "unit", "basis", "source", "as_of", "reason", "detail"}
        assert field["basis"] in {"held", "indicative", "missing"}
        assert (field["basis"] == "missing") == (field["value"] is None)
        assert (field["reason"] is not None) == (field["basis"] == "missing")
    price = gate["inputs"]["hub_price_eur_mwh"]
    assert price["value"] == pytest.approx(30.0) and price["basis"] == "held"
    tariff = gate["inputs"]["regas_tariff_eur_mwh"]
    assert tariff["value"] == pytest.approx(0.95) and tariff["source"].startswith("firm terms")
    # Nothing in the store gives a tank or a send-out cap: missing, with the reason, not typed in.
    assert gate["inputs"]["tank_capacity_mwh"]["basis"] == "missing"
    assert gate["inputs"]["max_sendout_mwh_per_day"]["reason"]


def test_the_terminals_own_rules_and_the_forecast_close_days_and_say_why(client):
    http, headers = client
    data = http.get(
        INPUTS, params={"as_of": AS_OF, "horizon_days": 14}, headers=headers["viewer"]
    ).json()["data"]
    assert data["horizon_days"] == 14
    gate = {t["terminal_id"]: t for t in data["terminals"]}["gate-terminal"]
    field = gate["inputs"]["available_arrival_days"]
    assert field["unit"] == "gas-day offsets" and field["basis"] == "held"
    assert 2 not in field["value"] and 1 in field["value"] and 12 in field["value"]
    detail = field["detail"]
    assert detail["closed_days"] == [2]
    day = {d["day"]: d for d in detail["days"]}[2]
    assert day["closed"] and "wind 31 kn above the terminal's 25 kn limit" in day["reason"]
    assert detail["attribution"] == "ECMWF Open Data (CC BY 4.0)"
    assert "ECMWF Open Data (CC BY 4.0)" in field["source"] and "kept by hand" in field["source"]
    assert detail["stated_limits"] == {"wind_kn": 25.0}
    turnaround = gate["inputs"]["berth_turnaround_days"]
    assert (turnaround["value"], turnaround["basis"], turnaround["unit"]) == (2.0, "held", "days")
    # A terminal with no rules, notices or forecast is missing, with the reason.
    for other in [t for t in data["terminals"] if t["terminal_id"] != "gate-terminal"]:
        assert other["inputs"]["available_arrival_days"]["basis"] == "missing"
        assert other["inputs"]["berth_turnaround_days"]["basis"] == "missing"
    bad = http.get(INPUTS, params={"horizon_days": 0}, headers=headers["viewer"])
    assert bad.status_code == 422


def test_the_web_reads_the_terminal_inputs_with_the_fields_the_route_returns(client):
    """The web's DTOs for this read match the route field for field (no OpenAPI response model)."""

    from scripts.ci.check_openapi_ts_drift import WEB_API_DIR, _extract_ts_interface_fields

    http, headers = client
    data = http.get(INPUTS, headers=headers["viewer"]).json()["data"]
    source = (WEB_API_DIR / "quantApi.ts").read_text(encoding="utf-8")
    terminal = data["terminals"][0]
    field = terminal["inputs"]["hub_price_eur_mwh"]
    for keys, interface in (
        (set(data), "LngMilpTerminalInputsDTO"),
        (set(terminal), "LngMilpHeldTerminalDTO"),
        (set(field), "LngMilpHeldInputDTO"),
    ):
        assert keys == _extract_ts_interface_fields(source, interface), interface
    names = {name for item in data["terminals"] for name in item["inputs"]}
    for name in names:
        assert f'"{name}"' in source, f"{name} is missing from LngMilpTerminalInputName"


def test_the_as_of_and_cargo_size_are_stated_back(client):
    http, headers = client
    as_of = "2026-12-18T09:00:00Z"
    data = http.get(
        INPUTS, params={"as_of": as_of, "arrival_month": "2027-02", "cargo_mwh": 500000},
        headers=headers["viewer"],
    ).json()["data"]
    assert (data["as_of"], data["arrival_month"], data["cargo_mwh"]) == (
        "2026-12-18T09:00:00+00:00", "2027-02", 500000.0,
    )
    bad = http.get(INPUTS, params={"arrival_month": "soon"}, headers=headers["viewer"])
    assert bad.status_code == 422


def test_permissions(client):
    http, headers = client
    assert http.get(INPUTS, headers=headers["admin"]).status_code == 403
    assert http.get(INPUTS).status_code in {401, 403}


def _body(**extra):
    return {
        "cargoes": [{"cargo_id": "C1", "loaded_energy_mwh": 900_000, "laytime_days": 1}],
        "terminals": [
            {
                "terminal_id": "T1", "hub": "TTF", "hub_price_eur_mwh": 35,
                "regas_tariff_eur_mwh": 1, "tank_capacity_mwh": 3_000_000,
                "initial_tank_mwh": 0, "max_sendout_mwh_per_day": 200_000,
            }
        ],
        "voyage_options": [
            {"cargo_id": "C1", "terminal_id": "T1", "speed_mode": "normal", "voyage_days": 10,
             "voyage_cost_eur": 500_000}
        ],
        "horizon_days": 28,
        **extra,
    }


def test_the_optimize_result_states_the_inputs_that_were_typed(client):
    http, headers = client
    typed = ["terminals[T1].hub_price_eur_mwh", "voyage_options[C1/T1/normal].voyage_days"]
    response = http.post(OPTIMIZE, json=_body(hand_entered=typed), headers=headers["analyst"])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["data"]["inputs_entered_by_hand"] == typed
    listed = {item["name"]: item for item in payload["meta"]["manual_inputs"]}
    assert set(listed) == set(typed)
    assert listed["terminals[T1].hub_price_eur_mwh"]["value"] == 35
    assert listed["voyage_options[C1/T1/normal].voyage_days"]["value"] == 10
    assert listed["terminals[T1].hub_price_eur_mwh"]["entered_by"]


def test_an_overridden_arrival_day_list_is_named_in_the_result(client):
    http, headers = client
    body = _body()
    body["terminals"][0]["available_arrival_days"] = [0, 1, 3, 4, 5]
    typed = ["terminals[T1].available_arrival_days"]
    response = http.post(OPTIMIZE, json={**body, "hand_entered": typed}, headers=headers["analyst"])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["data"]["inputs_entered_by_hand"] == typed
    assert payload["meta"]["manual_inputs"][0]["value"] == [0, 1, 3, 4, 5]
    # Sent as it came from terminal-inputs (not typed): nothing is named.
    plain = http.post(OPTIMIZE, json=body, headers=headers["analyst"])
    assert plain.json()["data"]["inputs_entered_by_hand"] == []


def test_a_request_without_hand_entered_still_works_and_says_none(client):
    http, headers = client
    response = http.post(OPTIMIZE, json=_body(), headers=headers["analyst"])
    assert response.status_code == 200, response.text
    assert response.json()["data"]["inputs_entered_by_hand"] == []
    assert response.json()["meta"]["manual_inputs"] == []


def test_a_path_that_names_nothing_in_the_request_is_refused(client):
    http, headers = client
    response = http.post(
        OPTIMIZE, json=_body(hand_entered=["terminals[T9].hub_price_eur_mwh"]),
        headers=headers["analyst"],
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "lng_milp_hand_entered_invalid"
    assert "terminals[T9]" in response.json()["detail"]["message"]
    unknown = http.post(OPTIMIZE, json=_body(typed=["x"]), headers=headers["analyst"])
    assert unknown.status_code == 422  # extra="forbid" still holds
