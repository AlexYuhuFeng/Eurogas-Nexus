"""Wave 9 trading-house RBAC hardening end-to-end HTTP tests.

Proves the four P0 trading-house role boundaries across the real FastAPI stack:

1. ``SCHEDULER`` can run scheduling/storage planning assessments (``scheduling.optimize``)
   while ``VIEWER`` is denied and ``SCHEDULER`` still cannot mutate contracts or deals.
2. ``RESEARCHER`` (quant / business analyst / trader lead) can run GOVERNED research and
   optimization workloads while being refused all commercial/desk writes (``portfolio.write``
   and ``gas_day.record``).
3. ``COMPLIANCE`` with explicit ``PERM:audit.read`` can read and verify the immutable audit
   trail (``GET /api/audit``, ``GET /api/audit/verify``) without ``ADMIN`` authority, while
   being refused audit mutation (``checkpoint``/``prune``), user administration, and Risk
   limit mutations such as a deal's hedge band (Compliance-vs-Risk SoD). Credit lines and
   mandates are set by nobody here: risk keeps them in the ETRM and they arrive by import.
4. ``ADMIN`` retains zero commercial capabilities (``scheduling.optimize`` excluded).
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.security.authorization import (
    COMMERCIAL_PERMISSIONS,
    ROLE_PERMISSIONS,
    Permission,
)
from eurogas_nexus.security.capabilities import (
    COMMERCIAL_CAPABILITIES,
    PLATFORM_ADMINISTRATION_CAPABILITIES,
    Capability,
)
from eurogas_nexus.security.identity import Role
from tests.api.test_risk_limits_api import PUBLIC_TOKEN, _setup


def _add_principal(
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
            data_scopes=data_scopes or ["*"],
        )
        if roles is not None:
            row.roles = roles
        if job_functions is not None:
            row.job_functions = job_functions
        _key, bearer = create_identity_api_key(
            session,
            row.principal_id,
            display_name=f"{name}-key",
            scopes=data_scopes or ["*"],
        )
        session.commit()
    return {
        "X-Eurogas-Api-Key": PUBLIC_TOKEN,
        "X-Eurogas-Identity": bearer,
    }


STORAGE_BODY = {
    "decision_context": "SANDBOX_SCENARIO",
    "facility": {
        "initial_inventory_mwh": 1000,
        "minimum_inventory_mwh": 0,
        "maximum_inventory_mwh": 2000,
        "maximum_injection_mwh": 500,
        "maximum_withdrawal_mwh": 500,
    },
    "periods": [
        {"period_id": "2026-06-01", "market_price_gbp_mwh": 28.0},
        {"period_id": "2026-12-01", "market_price_gbp_mwh": 42.0},
    ],
}

NOMINATION_BODY = {
    "decision_context": "SANDBOX_SCENARIO",
    "initial_quantity_mwh": 1000,
    "instructions": [
        {
            "submitted_at": datetime(2026, 6, 1, 9, 0, tzinfo=UTC).isoformat(),
            "requested_quantity_mwh": 1200,
        }
    ],
    "windows": [
        {
            "window_id": "W1",
            "opens_at": "08:00:00",
            "closes_at": "12:00:00",
            "maximum_change_mwh": 300,
        }
    ],
}

CONTRACT_BODY = {
    "contract_id": "wave9-test-contract",
    "contract_name": "Wave 9 Test GSA",
    "resource_type": "BEACH_DELIVERY",
    "delivery_point_name": "NBP",
    "gas_year": "2026/27",
    "delivery_quantity_mwh_per_day": 1000,
    "contract_price_gbp_mwh": 30.0,
    "settlement_frequency": "MONTHLY",
    "upstream_payment_lag_days": 20,
    "screen_sale_cash_lag_days": 5,
    "delivery_tolerance_pct": 5.0,
    "nomination_tolerance_pct": 5.0,
    "annual_financing_rate_pct": 4.5,
}

HEDGE_BAND_BODY = {"min_hedge_ratio_pct": 50, "max_hedge_ratio_pct": 90, "approval_ref": "CC-1"}


def test_scheduler_runs_planning_assessments_without_portfolio_write(tmp_path, monkeypatch) -> None:
    engine, _who = _setup(tmp_path, monkeypatch)
    scheduler = _add_principal(
        engine, name="sched1", role="SCHEDULER", job_functions=["OPERATIONS"]
    )
    viewer = _add_principal(
        engine, name="view1", role="VIEWER", job_functions=["FINANCE_SETTLEMENT"]
    )
    client = TestClient(create_app())

    assert client.get("/api/optimization/planning-inputs", headers=scheduler).status_code == 200
    assert (
        client.post(
            "/api/optimization/storage-dispatch", json=STORAGE_BODY, headers=scheduler
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/optimization/nomination-window", json=NOMINATION_BODY, headers=scheduler
        ).status_code
        == 200
    )

    # VIEWER is refused on all three scheduling planning endpoints.
    assert client.get("/api/optimization/planning-inputs", headers=viewer).status_code == 403
    assert (
        client.post(
            "/api/optimization/storage-dispatch", json=STORAGE_BODY, headers=viewer
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/optimization/nomination-window", json=NOMINATION_BODY, headers=viewer
        ).status_code
        == 403
    )

    # SCHEDULER still cannot mutate commercial contracts or deals.
    assert (
        client.post(
            "/api/route-cost/upstream-contracts", json=CONTRACT_BODY, headers=scheduler
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/desk/deals/manual",
            json={
                "hub": "TTF",
                "side": "buy",
                "volume": "100",
                "volume_unit": "MWh",
                "price": "32.0",
                "price_unit": "EUR/MWh",
                "counterparty": "Shell",
                "book": "europe-gas",
            },
            headers=scheduler,
        ).status_code
        == 403
    )


def test_researcher_computes_freely_but_cannot_write_portfolio_or_gas_day(
    tmp_path, monkeypatch
) -> None:
    engine, _who = _setup(tmp_path, monkeypatch)
    researcher = _add_principal(
        engine,
        name="quant1",
        role="RESEARCHER",
        job_functions=["QUANT_RESEARCHER", "HQ_BUSINESS_ANALYST"],
    )
    client = TestClient(create_app())

    # RESEARCHER can run GOVERNED optimization and scheduling reads/models.
    assert client.get("/api/optimization/planning-inputs", headers=researcher).status_code == 200
    assert (
        client.post(
            "/api/optimization/storage-dispatch", json=STORAGE_BODY, headers=researcher
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/optimization/contracts",
            json={
                "decision_context": "SANDBOX_SCENARIO",
                "market_price_gbp_mwh": 35.0,
                "demand_limit_mwh": 500.0,
                "resources": [
                    {
                        "resource_id": "r1",
                        "available_mwh": 500.0,
                        "unit_cost_gbp_mwh": 28.0,
                    }
                ],
            },
            headers=researcher,
        ).status_code
        == 200
    )

    # RESEARCHER is refused all commercial writes and gas-day status recording.
    assert (
        client.post(
            "/api/route-cost/upstream-contracts", json=CONTRACT_BODY, headers=researcher
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/route-cost/upstream-contracts/nbp-supply/retire",
            json={"reason": "test retire", "expected_edit_token": "tok-12345678"},
            headers=researcher,
        ).status_code
        == 403
    )
    assert (
        client.put(
            "/api/portfolio/lng-terminal-terms/grain",
            json={
                "name": "Isle of Grain",
                "hub": "NBP",
                "regas_tariff_per_mwh": 0.45,
                "fuel_retention_pct": 0.12,
                "source_note": "public tariff",
            },
            headers=researcher,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/desk/gas-day/status",
            json={
                "gas_day": "2026-06-01",
                "line_ref": "TTF:nbp-supply",
                "step": "nominate",
                "status": "done",
            },
            headers=researcher,
        ).status_code
        == 403
    )


def test_compliance_reads_audit_with_explicit_grant_and_respects_risk_sod(
    tmp_path, monkeypatch
) -> None:
    engine, _who = _setup(tmp_path, monkeypatch)
    compliance = _add_principal(
        engine,
        name="comp1",
        role="REVIEWER",
        job_functions=["LEGAL_COMPLIANCE"],
        data_scopes=["*", "PERM:audit.read"],
    )
    plain_reviewer = _add_principal(
        engine,
        name="risk1",
        role="REVIEWER",
        job_functions=["RISK_MANAGER"],
        data_scopes=["*"],
    )
    client = TestClient(create_app())

    # Compliance with PERM:audit.read can read & verify the immutable audit trail.
    assert client.get("/api/audit", headers=compliance).status_code == 200
    assert client.get("/api/audit/verify", headers=compliance).status_code == 200

    # Compliance cannot mutate audit state or administer users.
    assert client.post("/api/audit/checkpoint", headers=compliance).status_code == 403
    assert (
        client.post(
            "/api/audit/prune",
            json={"retention_days": 2557, "dry_run": True},
            headers=compliance,
        ).status_code
        == 403
    )
    assert client.get("/api/access/users", headers=compliance).status_code == 403

    # A reviewer without PERM:audit.read cannot read the audit trail.
    assert client.get("/api/audit", headers=plain_reviewer).status_code == 403
    assert client.get("/api/audit/verify", headers=plain_reviewer).status_code == 403

    # Compliance-vs-Risk SoD: Legal/Compliance cannot set a risk limit; Risk Manager can
    # (proposed for a second person's approval, P-17).
    band = "/api/portfolio/hedge-approvals/nbp-supply"
    comp_put = client.put(band, json=HEDGE_BAND_BODY, headers=compliance)
    assert comp_put.status_code == 403
    assert comp_put.json()["detail"]["code"] == "risk_function_required"

    risk_put = client.put(band, json=HEDGE_BAND_BODY, headers=plain_reviewer)
    assert risk_put.status_code == 202, risk_put.text


def test_admin_retains_zero_commercial_capabilities(tmp_path, monkeypatch) -> None:
    assert Permission.SCHEDULING_OPTIMIZE in COMMERCIAL_PERMISSIONS
    assert Permission.SCHEDULING_OPTIMIZE not in ROLE_PERMISSIONS[Role.ADMIN]
    assert Capability.SCHEDULING_OPTIMIZE in COMMERCIAL_CAPABILITIES
    assert Capability.SCHEDULING_OPTIMIZE not in PLATFORM_ADMINISTRATION_CAPABILITIES

    engine, _who = _setup(tmp_path, monkeypatch)
    admin = _add_principal(
        engine, name="admin1", role="ADMIN", job_functions=["PLATFORM_ADMINISTRATOR"]
    )
    client = TestClient(create_app())
    assert client.get("/api/optimization/planning-inputs", headers=admin).status_code == 403
