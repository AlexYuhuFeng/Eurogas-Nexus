"""A contract's term bank over HTTP: reading the signed copy into proposals, a person confirming,
changing and removing terms, the methodology and ledger the confirmed terms set up, and the
model's proposals only when the administrator allows contract text to be sent.

The clock is pinned at 10:00 UTC on 2026-12-03. A trader (analyst) and a reviewer. The contract,
its document and its quantities are invented test fixtures.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.api.routes.public import contract_terms as term_routes
from eurogas_nexus.core.config import Settings
from eurogas_nexus.core.report_files import pdf_bytes
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AuditEventRecord,
    ContractDeliveryRecord,
    ContractDocumentRecord,
    ContractTermRecord,
)
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.domain.beach.quantities import to_mwh
from eurogas_nexus.domain.contracts.examples import beach_terms
from tests.support.clock import freeze_module_clock

TOKEN = "test-public-api-token"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
CONTRACT = "beach-brack"
BASE = f"/api/contracts/{CONTRACT}/terms"
DOCUMENT = [
    "BEACH GAS SALE AGREEMENT between Brackwater Producers (invented) and the Buyer",
    "Daily Contract Quantity: 200,000 therms per day at the Brackwater entry point",
    "Delivery tolerance: plus or minus 15 % of the DCQ",
    "Take or pay: in each Gas Year the Buyer shall take or pay for 85% of the Annual Contract "
    "Quantity",
    "Make-up: gas paid for and not taken may be taken within two Gas Years",
    "Payment: invoices are payable on the 30th day after the invoice date",
    "Force majeure: neither party is liable for a failure to perform caused by force majeure",
    "This agreement is governed by the laws of England and Wales.",
]


def _pdf(lines: list[str]) -> bytes:
    return pdf_bytes([{"Clause": line} for line in lines], title="Agreement")


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'terms.sqlite').as_posix()}"
    Base.metadata.create_all(create_engine(url, future=True))
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    freeze_module_clock(monkeypatch, term_routes, NOW)
    heads = {}
    with Session(create_engine(url, future=True)) as session:
        for name, role in (("trader", "ANALYST"), ("reviewer", "REVIEWER")):
            row = create_identity_principal(session, name=name, display_name=name, role=role,
                                            data_scopes=["*"])
            _key, bearer = create_identity_api_key(session, row.principal_id,
                                                   display_name="terms", scopes=["*"])
            heads[name] = {"X-Eurogas-Api-Key": TOKEN, "X-Eurogas-Identity": bearer}
        session.commit()
    client = TestClient(create_app(Settings(api_profile="release")))
    made = client.post("/api/route-cost/upstream-contracts", headers=heads["trader"], json={
        "contract_id": CONTRACT, "contract_name": "Brackwater beach",
        "contract_kind": "BEACH_SUPPLY",
        "kind_terms": beach_terms(date(2026, 10, 15), "gb_month_average")})
    assert made.status_code == 200, made.text
    return client, heads, url


def _upload(client, heads, *, use_model: bool = False, lines=DOCUMENT):
    query = "?file_name=Brackwater%20agreement.pdf" + ("&use_model=true" if use_model else "")
    return client.post(f"{BASE}/documents{query}", content=_pdf(lines),
                       headers={**heads["trader"], "Content-Type": "application/pdf"})


def test_a_reviewer_reads_and_never_records(desk) -> None:
    client, heads, _url = desk
    assert client.get(BASE, headers=heads["reviewer"]).status_code == 200
    assert client.get(f"{BASE}/ledger", headers=heads["reviewer"]).status_code == 200
    refused = client.put(f"{BASE}/governing_law", headers=heads["reviewer"], json={
        "term_type": "governing_law", "params": {"text": "English law"}, "status": "confirmed"})
    assert refused.status_code == 403
    assert refused.json()["detail"]["permission"] == "portfolio.write"
    uploaded = client.post(f"{BASE}/documents", content=_pdf(DOCUMENT),
                           headers={**heads["reviewer"], "Content-Type": "application/pdf"})
    assert uploaded.status_code == 403
    assert client.get("/api/contracts/no-such/terms",
                      headers=heads["reviewer"]).status_code == 404


def test_the_document_is_read_into_proposals_that_drive_nothing(desk) -> None:
    client, heads, url = desk
    response = _upload(client, heads)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    proposed = {item["term_key"]: item for item in data["proposed"]}
    assert set(proposed) >= {"daily_contract_quantity", "delivery_tolerance", "take_or_pay",
                             "make_up", "payment", "governing_law", "force_majeure"}
    assert proposed["daily_contract_quantity"]["params"]["unit"] == "th/d"
    assert proposed["take_or_pay"]["params"] == {"pct": "85.0", "period": "gas_year"}
    assert proposed["make_up"]["params"]["within_years"] == 2
    assert proposed["payment"]["params"] == {"days": 30, "basis": "calendar"}
    assert "200,000 therms" in proposed["daily_contract_quantity"]["evidence"]
    assert all(item["page"] == 1 and item["origin"] == "document" for item in proposed.values())
    assert data["document"]["signature_fields"] == 0
    assert "no digital signature" in data["document"]["signature_reading"]
    assert data["ai"] == "off"
    read = client.get(BASE, headers=heads["trader"]).json()["data"]
    assert read["waiting"] == len(proposed)
    assert read["methodology"] == []
    assert all(term["in_force"] is None for term in read["terms"])
    ledger = client.get(f"{BASE}/ledger", headers=heads["trader"]).json()
    assert ledger["data"]["missing"] == ["daily_contract_quantity"]
    with Session(create_engine(url, future=True)) as session:
        doc = session.query(ContractDocumentRecord).one()
        assert len(doc.sha256) == 64 and doc.file_name == "Brackwater agreement.pdf"
        assert {row.book_id for row in session.query(ContractTermRecord)} == {None}
        audit = session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "contract.terms.document").one()
        assert doc.sha256 in audit.detail
    # Reading the same copy again records nothing new.
    again = _upload(client, heads).json()["data"]
    assert again["proposed"] == [] and len(again["already_held"]) == len(proposed)


def test_a_person_confirms_changes_and_removes_and_the_ledger_follows(desk) -> None:
    client, heads, url = desk
    _upload(client, heads)
    for key in ("daily_contract_quantity", "delivery_tolerance"):
        confirmed = client.put(f"{BASE}/{key}", headers=heads["trader"],
                               json={"status": "confirmed", "reason": "checked on page 1"})
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["data"]["origin"] == "document"
        assert confirmed.json()["data"]["page"] == 1
    # The trader reads the take-or-pay as monthly, and make-up above the take-or-pay quantity.
    changed = client.put(f"{BASE}/take_or_pay", headers=heads["trader"], json={
        "params": {"pct": 85, "period": "month"}, "status": "confirmed",
        "reason": "the schedule on page 4 is monthly"})
    assert changed.status_code == 200 and changed.json()["data"]["origin"] == "hand"
    client.put(f"{BASE}/make_up", headers=heads["trader"], json={
        "params": {"within_years": 2, "recovered_above": "take_or_pay_quantity"},
        "status": "confirmed", "reason": "clause 9"})
    again = client.put(f"{BASE}/make_up", headers=heads["trader"], json={
        "params": {"within_years": 2, "recovered_above": "take_or_pay_quantity"},
        "status": "confirmed"})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "term_unchanged"
    bad = client.put(f"{BASE}/take_or_pay", headers=heads["trader"], json={
        "params": {"pct": 185, "period": "month"}, "status": "confirmed"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "bad_term_params"

    read = client.get(BASE, headers=heads["trader"]).json()["data"]
    steps = {item["calculation"]: item for item in read["methodology"]}
    assert set(steps) == {"tolerance_band", "take_or_pay", "make_up"}
    assert "each calendar month" in steps["take_or_pay"]["words"]
    assert "200,000 th/d" in steps["take_or_pay"]["words"]
    differs = {item["term"]: item for item in read["differs_from_contract_record"]}
    assert differs["take_or_pay"]["contract_record"]["period"] == "contract_year"
    assert "daily_contract_quantity" not in differs

    dcq_mwh = to_mwh(__import__("decimal").Decimal(200000), "th/d")
    with Session(create_engine(url, future=True)) as session:
        day = date(2026, 10, 1)
        while day <= date(2026, 12, 2):
            taken = 0.0 if day.month == 10 else float(dcq_mwh) * 1.15
            session.add(ContractDeliveryRecord(
                contract_id=CONTRACT, gas_day=day, allocated_mwh=taken, source_system="TEST",
                source_reference="test allocation", updated_at_utc=NOW))
            day += timedelta(days=1)
        session.commit()
    ledger = client.get(f"{BASE}/ledger?first=2026-11-29&last=2026-12-02",
                        headers=heads["trader"]).json()["data"]
    october, november, december = ledger["periods"]
    assert october["status"] == "over"
    assert october["shortfall"] == october["take_or_pay_quantity"]
    assert november["shortfall"] == "0.000" and float(november["make_up_taken"]) > 0
    assert december["status"] == "running"
    balance = float(ledger["make_up"]["balance"])
    assert balance == pytest.approx(float(october["shortfall"])
                                    - float(november["make_up_taken"]), abs=0.01)
    assert ledger["days"][0]["band_reading"] == "within the band"

    refused = client.put(f"{BASE}/make_up", headers=heads["trader"], json={"status": "removed"})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "reason_required"
    removed = client.put(f"{BASE}/make_up", headers=heads["trader"],
                         json={"status": "removed", "reason": "deleted by the side letter"})
    assert removed.status_code == 200
    read = client.get(BASE, headers=heads["trader"]).json()["data"]
    assert "make_up" not in {item["calculation"] for item in read["methodology"]}
    history = client.get(f"{BASE}/make_up/revisions", headers=heads["trader"]).json()["data"]
    assert [item["status"] for item in history["revisions"]] == [
        "proposed", "confirmed", "removed"]
    rejected = client.put(f"{BASE}/force_majeure", headers=heads["trader"],
                          json={"status": "rejected", "reason": "a heading, not the clause"})
    assert rejected.status_code == 200
    with Session(create_engine(url, future=True)) as session:
        actions = [row.action for row in session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "contract.terms.update")]
        assert len(actions) == 6


def test_the_model_proposes_only_when_contract_text_may_be_sent(desk, monkeypatch) -> None:
    client, heads, url = desk
    from eurogas_nexus.api.routes.public import explain
    from eurogas_nexus.application import ai_controls

    lines = [*DOCUMENT, "Gas quality: the gas delivered shall meet the entry specification of "
                        "the system at the entry point"]
    calls: list[int] = []

    def model(messages):
        calls.append(1)
        return json.dumps({"terms": [
            {"term_type": "other",
             "params": {"text": "Gas quality: the entry specification of the system applies"},
             "page": 1, "quote": "shall meet the entry specification of the system"},
            {"term_type": "termination", "params": {"text": "either party may terminate"},
             "page": 1, "quote": "either party may terminate on notice"},
        ]})

    monkeypatch.setattr(explain, "_model_for", lambda *args, **kwargs: model)
    off = _upload(client, heads, use_model=True, lines=lines).json()
    assert calls == [] and off["data"]["ai"] == "off"
    assert any("does not allow contract text" in item for item in off["meta"]["warnings"])

    monkeypatch.setattr(ai_controls, "ai_sharing",
                        lambda session=None: {"deal_level": True, "counterparty_names": True})
    on = _upload(client, heads, use_model=True, lines=lines).json()["data"]
    assert calls == [1] and on["ai"] == "used"
    by_model = [item for item in on["proposed"] if item["origin"] == "model"]
    assert [item["term_key"] for item in by_model] == ["other-1"]
    assert [item["term_type"] for item in on["set_aside"]] == ["termination"]
    with Session(create_engine(url, future=True)) as session:
        assert session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "ai.contract_terms_draft").count() == 1
    read = client.get(BASE, headers=heads["trader"]).json()["data"]
    cap = next(item for item in read["terms"] if item["term_key"] == "other-1")
    assert cap["in_force"] is None and cap["pending"]["origin"] == "model"
