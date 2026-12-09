"""Wave 1 / Cycle 10 security hardening tests: non-linear RBAC, IPV, SoD, Chinese Wall & books."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.security.chinese_wall import (
    WALL_PROP_TRADING,
    WALL_REGULATED_INFRA,
    WALL_REMIT_INSIDE_INFO,
    check_chinese_wall,
    wall_membership_conflicts,
)
from eurogas_nexus.security.desk_functions import (
    DeskFunction,
    desk_function_conflicts,
    normalize_desk_functions,
)
from eurogas_nexus.security.segregation import grant_conflict
from tests.api.test_risk_limits_api import PUBLIC_TOKEN, _setup


def _mk_principal(
    engine,
    *,
    name: str,
    role: str,
    roles: list[str] | None = None,
    job_functions: list[str] | None = None,
    data_scopes: list[str] | None = None,
) -> dict[str, str]:
    with Session(engine) as session:
        row = create_identity_principal(
            session,
            name=name,
            display_name=name,
            role=role,
            data_scopes=data_scopes if data_scopes is not None else ["*"],
        )
        if roles is not None:
            row.roles = roles
        if job_functions is not None:
            row.job_functions = job_functions
        _key, bearer = create_identity_api_key(
            session,
            row.principal_id,
            display_name=f"{name}-key",
            scopes=data_scopes if data_scopes is not None else ["*"],
        )
        session.commit()
    return {
        "X-Eurogas-Api-Key": PUBLIC_TOKEN,
        "X-Eurogas-Identity": bearer,
    }


def test_risk_reviewer_can_access_governed_analytics_reads(tmp_path, monkeypatch) -> None:
    engine, _who = _setup(tmp_path, monkeypatch)
    risk = _mk_principal(
        engine,
        name="risk-analytics",
        role="REVIEWER",
        job_functions=["RISK_MANAGER"],
        data_scopes=["*"],
    )
    client = TestClient(create_app())
    resp = client.get("/api/reports/portfolio", headers=risk)
    assert resp.status_code != 403, resp.text


def test_independent_ipv_valuation_control_can_submit_firm_marks_without_analyst(
    tmp_path, monkeypatch
) -> None:
    engine, _who = _setup(tmp_path, monkeypatch)
    ipv = _mk_principal(
        engine,
        name="ipv-controller",
        role="REVIEWER",
        job_functions=["VALUATION_CONTROL"],
        data_scopes=["BOOKS:*", "PERM:valuation.mark.write"],
    )
    dual_ipv_trader = _mk_principal(
        engine,
        name="dual-ipv-trader",
        role="ANALYST",
        roles=["ANALYST", "REVIEWER"],
        job_functions=["TRADER", "VALUATION_CONTROL"],
        data_scopes=["BOOKS:*", "PERM:valuation.mark.write"],
    )
    client = TestClient(create_app())
    grid = {"marks": [{"hub": "TTF", "period": "2027-01", "value": 31.2, "unit": "EUR/MWh"}]}

    allowed = client.put("/api/market/firm-marks", headers=ipv, json=grid)
    assert allowed.status_code in (200, 202), allowed.text

    refused = client.put("/api/market/firm-marks", headers=dual_ipv_trader, json=grid)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "segregation_of_duties"


def test_analyst_blocked_at_route_gate_on_risk_limit_mutations(tmp_path, monkeypatch) -> None:
    engine, _who = _setup(tmp_path, monkeypatch)
    trader = _mk_principal(
        engine,
        name="plain-trader",
        role="ANALYST",
        job_functions=["TRADER"],
        data_scopes=["*"],
    )
    client = TestClient(create_app())
    refused = client.put(
        "/api/opportunities/settings",
        json={"persistence": 2},
        headers=trader,
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "risk_function_required"


def test_data_ops_cannot_modify_trading_books(tmp_path, monkeypatch) -> None:
    engine, _who = _setup(tmp_path, monkeypatch)
    data_ops = _mk_principal(
        engine,
        name="data-ops-1",
        role="OPERATOR",
        job_functions=["DATA_OPERATOR"],
        data_scopes=["DEMO", "ETRM"],
    )
    client = TestClient(create_app())
    refused = client.put(
        "/api/portfolio/books/eu-gas",
        headers=data_ops,
        json={"name": "EU Gas", "legal_entity": "EGN-NL", "region": "europe", "business": "gas"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "data_ops_cannot_modify_books"


def test_desk_functions_sod_matrix_and_chinese_wall() -> None:
    funcs = normalize_desk_functions(["TRADER", "VALUATION_CONTROL", "RISK_MANAGER"])
    assert DeskFunction.TRADER in funcs
    assert DeskFunction.VALUATION_CONTROL in funcs
    assert DeskFunction.MARKET_RISK in funcs
    conflicts = desk_function_conflicts(["TRADER", "VALUATION_CONTROL"])
    assert len(conflicts) == 1
    assert conflicts[0]["code"] == "segregation_of_duties"

    warning = grant_conflict(["ANALYST"], job_functions=["TRADER", "SETTLEMENTS_BACK_OFFICE"])
    assert warning is not None and warning["code"] == "segregation_of_duties"

    # Chinese Wall: wildcard '*' NEVER crosses a wall.
    wildcard_trader = SimpleNamespace(data_scopes=("*", "WALL:PROP_TRADING"))
    blocked_infra = check_chinese_wall(wildcard_trader, WALL_REGULATED_INFRA)
    assert blocked_infra.allowed is False
    assert blocked_infra.code == "chinese_wall_barrier"

    blocked_inside = check_chinese_wall(wildcard_trader, WALL_REMIT_INSIDE_INFO)
    assert blocked_inside.allowed is False
    assert blocked_inside.code == "chinese_wall_clearance_required"

    cleared_inside = SimpleNamespace(data_scopes=("WALL:REMIT_INSIDE_INFO",))
    assert check_chinese_wall(cleared_inside, WALL_REMIT_INSIDE_INFO).allowed is True

    conflicted = SimpleNamespace(
        data_scopes=(f"WALL:{WALL_PROP_TRADING}", f"WALL:{WALL_REGULATED_INFRA}")
    )
    assert len(wall_membership_conflicts(conflicted)) == 1
    assert check_chinese_wall(conflicted, WALL_PROP_TRADING).allowed is False
