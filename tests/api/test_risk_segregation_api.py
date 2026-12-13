"""Segregation of duties and audited partial updates on the risk function's reference data.

Persona review findings P-01 and P-02 (standard B7, F3, F4): a person who also trades may not
set the limits their deals are measured against, a mandate cannot be one's own under any of
one's names, and a change that leaves a field out keeps it rather than clearing it.

Credit lines and mandates are kept by risk in the ETRM and arrive by import only (Decision
44): nobody, a trader included, sets one in the product, and the import keeps what a file
leaves out and audits each field's before and after.
"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.db.models import AuditEventRecord, CreditLineRecord, IdentityPrincipalRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.security.segregation import risk_function_refusal
from tests.api.test_risk_limits_api import PUBLIC_TOKEN, _h, _import, _setup


def _add_dual_role(engine, who):
    """A trader who was also given REVIEWER: the combination segregation refuses."""

    with Session(engine) as session:
        row = create_identity_principal(
            session, name="dual", display_name="Dual Role", role="ANALYST", data_scopes=["*"]
        )
        row.roles = ["ANALYST", "REVIEWER"]
        _key, bearer = create_identity_api_key(
            session, row.principal_id, display_name="t", scopes=["*"]
        )
        session.commit()
        who["dual"] = {
            "X-Eurogas-Api-Key": PUBLIC_TOKEN,
            "X-Eurogas-Identity": bearer,
            "principal": row.principal_id,
        }


LINE_FILE = (
    "counterparty_id,name,aliases,limit_amount,currency,collateral_amount,contract_ids\n"
    "CNA,Centrica plc,CENTRICA,1000000,GBP,0,nbp-supply\n"
)


def test_refusal_names_the_rule():
    assert risk_function_refusal(SimpleNamespace(role="VIEWER", roles=()), what="X")["code"] == (
        "risk_function_required"
    )
    # ANALYST outranks REVIEWER, so rank is not the test: the role itself is.
    assert risk_function_refusal(SimpleNamespace(role="ANALYST", roles=()), what="X")["code"] == (
        "risk_function_required"
    )
    dual = risk_function_refusal(
        SimpleNamespace(role="ANALYST", roles=("REVIEWER", "ANALYST")), what="Credit lines"
    )
    assert dual["code"] == "segregation_of_duties" and "ANALYST" in dual["message"]
    assert risk_function_refusal(SimpleNamespace(role="REVIEWER", roles=()), what="X") is None


def test_a_trader_who_is_also_a_reviewer_cannot_set_limits(tmp_path, monkeypatch):
    engine, who = _setup(tmp_path, monkeypatch)
    _add_dual_role(engine, who)
    with Session(engine) as session:
        assert session.get(IdentityPrincipalRecord, who["dual"]["principal"]).roles == [
            "ANALYST",
            "REVIEWER",
        ]
    client = TestClient(create_app())
    band = {"min_hedge_ratio_pct": 50, "max_hedge_ratio_pct": 90}
    # Limits wait for a second person (P-17, 202); opportunity thresholds apply at once.
    # Credit lines and mandates are set by nobody here (they arrive by the ETRM import).
    attempts = (
        ("/api/portfolio/hedge-approvals/nbp-supply", band, 202),
        ("/api/opportunities/settings", {"persistence": 2}, 200),
    )
    for path, body, status in attempts:
        refused = client.put(path, json=body, headers=_h(who, "dual"))
        assert refused.status_code == 403, (path, refused.text)
        assert refused.json()["detail"]["code"] == "segregation_of_duties", path
        allowed = client.put(path, json=body, headers=_h(who, "risk"))
        assert allowed.status_code == status, (path, allowed.text)
        if status == 202:
            # Nor may the dual-role person approve someone else's limit change.
            change_id = allowed.json()["data"]["change"]["change_id"]
            approve = client.post(
                f"/api/portfolio/change-requests/{change_id}/approve", headers=_h(who, "dual")
            )
            assert approve.status_code == 403, (path, approve.text)
            assert approve.json()["detail"]["code"] == "segregation_of_duties", path
    for path in ("/api/portfolio/credit-lines/CNA", "/api/portfolio/trader-mandates/M9"):
        gone = client.put(path, json={"name": "x"}, headers=_h(who, "dual"))
        assert gone.status_code in (404, 405), (path, gone.status_code)


def test_a_mandate_cannot_be_ones_own_under_any_name(tmp_path, monkeypatch):
    """No one sets a mandate in the product, so no trader sets their own, under any name."""

    from eurogas_nexus.db.models import TraderMandateRecord

    engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    for trader in ("jdoe", " JDoe ", who["jdoe"]["principal"]):
        body = {
            "trader": trader,
            "display_name": "J. Doe",
            "hubs": ["NBP"],
            "max_net_mwh_per_month": 5_000,
        }
        own = client.put("/api/portfolio/trader-mandates/M1", json=body, headers=_h(who, "jdoe"))
        assert own.status_code in (404, 405), (trader, own.status_code)
    with Session(engine) as session:
        assert session.query(TraderMandateRecord).count() == 0


def test_a_credit_line_import_keeps_what_it_leaves_out_and_audits_the_diff(
    tmp_path, monkeypatch
):
    engine, who = _setup(tmp_path, monkeypatch)
    _import(engine, "etrm.credit_lines.v1", LINE_FILE)

    # Raise the limit only: the contract links must survive (P-01: before this fix the
    # omitted list became empty and the breach measured against the contract vanished).
    raised = _import(
        engine,
        "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency\nCNA,Centrica plc,2000000,GBP\n",
    )
    assert raised.updated == 1
    with Session(engine) as session:
        line = session.get(CreditLineRecord, "CNA")
        assert line.contract_ids == ["nbp-supply"]
        assert line.limit_amount == 2_000_000
        assert line.aliases == ["CENTRICA"]

    # Unlinking is still possible, but only when the file carries the column, blank.
    unlinked = _import(
        engine,
        "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency,contract_ids\n"
        "CNA,Centrica plc,2000000,GBP,\n",
    )
    assert unlinked.updated == 1

    # Nothing to change writes nothing.
    unchanged = _import(
        engine,
        "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency,contract_ids\n"
        "CNA,Centrica plc,2000000,GBP,\n",
    )
    assert (unchanged.updated, unchanged.unchanged) == (0, 1)

    with Session(engine) as session:
        rows = (
            session.query(AuditEventRecord)
            .filter_by(action="risk.credit_line.import")
            .order_by(AuditEventRecord.event_ts_utc, AuditEventRecord.event_id)
            .all()
        )
        details = [row.detail for row in rows]
        summaries = [(row.before_summary, row.after_summary) for row in rows]
        principals = {row.principal for row in rows}
    assert len(details) == 3
    assert "limit_amount: 1000000" in details[1] and "-> 2000000" in details[1]
    assert summaries[1] == ({"limit_amount": 1_000_000}, {"limit_amount": 2_000_000})
    assert "contract_ids: ['nbp-supply'] -> None" in details[2]
    assert summaries[2] == ({"contract_ids": ["nbp-supply"]}, {"contract_ids": None})
    # Each applied change names where it came from.
    assert principals == {"import:ETRM"}
