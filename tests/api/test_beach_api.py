"""Beach delivery over HTTP: records, permissions, audit and the reads built on them.

One beach contract from the GB day-ahead template, gas day 2026-12-04, the clock pinned at
10:00 UTC on 2026-12-03. A scheduler records the day; an analyst enters the benchmark; a
reviewer reads and never writes. The product sends nothing: every write is a record of what a
person did elsewhere, audited.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.api.routes.public import beach as beach_routes
from eurogas_nexus.core.config import Settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AuditEventRecord,
    BeachDailyQuantityRecord,
    CapacityBookingRecord,
    ContractDeliveryRecord,
    GasDayNominationEventRecord,
)
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.domain.contracts.examples import beach_terms, tender_terms
from tests.support.clock import freeze_module_clock

TOKEN = "test-public-api-token"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
TODAY = date(2026, 12, 3)
BASE = "/api/desk/beach"
CONTRACT = "beach-esker"


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'beach.sqlite').as_posix()}"
    Base.metadata.create_all(create_engine(url, future=True))
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    freeze_module_clock(monkeypatch, beach_routes, NOW)
    heads = {}
    with Session(create_engine(url, future=True)) as session:
        for role in ("ANALYST", "SCHEDULER", "REVIEWER", "VIEWER"):
            row = create_identity_principal(session, name=role.lower(), display_name=role,
                                            role=role, data_scopes=["*"])
            _key, bearer = create_identity_api_key(session, row.principal_id,
                                                   display_name="beach", scopes=["*"])
            heads[role] = {"X-Eurogas-Api-Key": TOKEN, "X-Eurogas-Identity": bearer}
        session.commit()
    client = TestClient(create_app(Settings(api_profile="release")))
    made = client.post("/api/route-cost/upstream-contracts", headers=heads["ANALYST"], json={
        "contract_id": CONTRACT, "contract_name": "Esker beach", "contract_kind": "BEACH_SUPPLY",
        "kind_terms": beach_terms(TODAY),
    })
    assert made.status_code == 200, made.text
    assert made.json()["data"]["boundary_issues"] == []
    return client, heads, url


def _record_the_day(client, heads) -> None:
    scheduler = heads["SCHEDULER"]
    for path, body in [
        ("nominations", {"gas_day": "2026-12-04", "quantity": "480000"}),
        ("capacity", {"stage": "annual", "first_gas_day": "2026-10-01",
                      "last_gas_day": "2027-09-30", "quantity": "10000000",
                      "price": "0.0100", "price_unit": "p/kWh/d"}),
        ("capacity", {"stage": "monthly", "first_gas_day": "2026-12-01",
                      "last_gas_day": "2026-12-31", "quantity": "2500000",
                      "price": "0.0150", "price_unit": "p/kWh/d"}),
        ("instructions", {"gas_day": "2026-12-04", "status": "prepared", "quantity": "480000"}),
        ("instructions", {"gas_day": "2026-12-04", "status": "sent",
                          "sent_at": "2026-12-03T09:40:00+00:00"}),
        ("instructions", {"gas_day": "2026-12-04", "status": "confirmed",
                          "quantity": "480000"}),
        ("allocations", {"gas_day": "2026-12-04", "quantity": "478500"}),
    ]:
        answer = client.post(f"{BASE}/{CONTRACT}/{path}", json=body, headers=scheduler)
        assert answer.status_code == 200, (path, answer.text)
    benchmark = client.post(f"{BASE}/benchmarks", headers=heads["ANALYST"], json={
        "series": "nbp-da-assessment", "period": "2026-12-04", "value": "70.00",
        "unit": "GBp/th", "licence": "licensed"})
    assert benchmark.status_code == 200, benchmark.text


def test_a_reviewer_and_a_viewer_read_and_never_write(desk) -> None:
    client, heads, _url = desk
    writes = [
        (f"{BASE}/{CONTRACT}/nominations", {"gas_day": "2026-12-04", "quantity": "1"}),
        (f"{BASE}/{CONTRACT}/allocations", {"gas_day": "2026-12-04", "quantity": "1"}),
        (f"{BASE}/{CONTRACT}/capacity", {"stage": "daily", "first_gas_day": "2026-12-04",
                                         "quantity": "1"}),
        (f"{BASE}/{CONTRACT}/capacity/BEACH:x/confirm", {}),
        (f"{BASE}/{CONTRACT}/instructions", {"gas_day": "2026-12-04", "status": "prepared"}),
        (f"{BASE}/benchmarks", {"series": "s", "period": "2026-12", "value": "1",
                                "unit": "GBp/th", "licence": "public"}),
    ]
    for role in ("REVIEWER", "VIEWER"):
        for path, body in writes:
            refused = client.post(path, json=body, headers=heads[role])
            assert refused.status_code == 403, (role, path, refused.text)
        imported = client.post(f"{BASE}/benchmarks/import?licence=public", headers={
            **heads[role], "Content-Type": "text/csv"}, content="series,period,value,unit\n")
        assert imported.status_code == 403
        assert client.get(f"{BASE}/operations", headers=heads[role]).status_code == 200


def test_a_scheduler_records_the_day_and_an_analyst_the_benchmark(desk) -> None:
    client, heads, url = desk
    # A scheduler holds gas_day.record, not portfolio.write: the benchmark is the trader's.
    refused = client.post(f"{BASE}/benchmarks", headers=heads["SCHEDULER"], json={
        "series": "nbp-da-assessment", "period": "2026-12-04", "value": "70",
        "unit": "GBp/th", "licence": "licensed"})
    assert refused.status_code == 403
    assert refused.json()["detail"]["permission"] == "portfolio.write"
    _record_the_day(client, heads)

    with Session(create_engine(url, future=True)) as session:
        actions = sorted(row.action for row in session.query(AuditEventRecord)
                         .filter(AuditEventRecord.event_type == "desk.beach").all())
        assert actions == sorted([
            "beach.nomination.record", "beach.capacity.record", "beach.capacity.record",
            "beach.instruction.prepared", "beach.instruction.sent",
            "beach.instruction.confirmed", "beach.allocation.record",
            "beach.benchmark.record",
        ])
        principals = {row.principal for row in session.query(AuditEventRecord)
                      .filter(AuditEventRecord.event_type == "desk.beach").all()}
        assert principals == {"scheduler", "analyst"}
        # The newest nomination and allocation are mirrored to the delivery record (MWh).
        delivery = session.get(ContractDeliveryRecord, (CONTRACT, date(2026, 12, 4)))
        assert delivery.nominated_mwh == pytest.approx(14067.411, abs=1e-3)
        assert delivery.allocated_mwh == pytest.approx(14023.451, abs=1e-3)
        quantities = session.query(BeachDailyQuantityRecord).all()
        assert {(row.kind, row.quantity_unit, row.revision) for row in quantities} == {
            ("nomination", "th/d", 1), ("allocation", "th/d", 1)}
        bookings = session.query(CapacityBookingRecord).filter(
            CapacityBookingRecord.contract_id == CONTRACT).all()
        assert {row.stage_key for row in bookings} == {"annual", "monthly"}
        events = session.query(GasDayNominationEventRecord).all()
        assert {row.agent for row in events} == {"scheduling agent"}
        assert [row.status for row in sorted(events, key=lambda r: r.status)] == [
            "confirmed", "sent", "to_send"]

    # A second nomination is a new revision; the first stays.
    again = client.post(f"{BASE}/{CONTRACT}/nominations", headers=heads["SCHEDULER"],
                        json={"gas_day": "2026-12-04", "quantity": "490000"})
    assert again.json()["data"]["revision"] == 2


def test_operations_reads_today_and_tomorrow_with_units_sources_and_deadlines(desk) -> None:
    client, heads, _url = desk
    _record_the_day(client, heads)
    answer = client.get(f"{BASE}/operations", headers=heads["REVIEWER"])
    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert [(day["gas_day"], day["label"]) for day in data["gas_days"]] == [
        ("2026-12-03", "today"), ("2026-12-04", "tomorrow")]
    row = data["gas_days"][1]["contracts"][0]
    assert row["expected_flow"] | {"as_of": None} == {
        "value": "480000", "unit": "th/d", "basis": "nomination",
        "source": "entered by hand (revision 1, recorded by scheduler)", "as_of": None}
    assert row["nomination"]["status"] == "received"
    assert row["capacity"]["unit"] == "kWh/d"
    assert [stage["status"] for stage in row["capacity"]["stages"]] == [
        "held", "closed_short", "open"]
    assert row["next_deadline"]["stage"] == "daily"
    assert row["next_deadline"]["closes_local"] == "2026-12-03T15:00:00+00:00"
    assert row["next_deadline"]["zone"] == "Europe/London"
    # 1,567,411.368 kWh/d over x 3 x 0.015 p/kWh/d (the day's highest recorded price).
    assert row["overrun_if_unchanged"]["cost"] == "705.34"
    assert row["instruction"]["status"] == "confirmed"
    assert row["instruction"]["agent"] == "scheduling agent"
    assert row["instruction"]["sent_by"] == "scheduler"
    # Sent at 09:40 UTC, recorded at 10:00: the deadlines are read against the sent time.
    instruction = row["instruction"]
    assert instruction["sent_at_utc"] == "2026-12-03T09:40:00+00:00"
    assert instruction["sent_recorded_at_utc"] == "2026-12-03T10:00:00+00:00"
    assert instruction["timing"]["read_against"] == "sent_at"
    assert instruction["timing"]["reading"] == "before_nomination_deadline"
    assert instruction["timing"]["instruction_cut_off"]["local"] == "2026-12-03T13:30:00+00:00"
    assert instruction["timing"]["nomination_deadline"]["local"] == (
        "2026-12-03T14:30:00+00:00")
    assert instruction["timing"]["renominations_close"]["local"] == (
        "2026-12-05T03:00:00+00:00")
    assert instruction["timing"]["source"] == "UNC TPD Section C 1.2 and 4.1.3(b)"
    assert row["confirmed_quantity"]["value"] == "480000"
    assert row["allocation"]["value"] == "478500"
    # Nothing recorded for today: the contract quantity, said as such.
    today = data["gas_days"][0]["contracts"][0]
    assert today["expected_flow"]["basis"] == "contract_quantity"
    assert today["nomination"]["status"] == "not_received"
    assert today["instruction"]["status"] == "not_prepared"
    assert today["instruction"]["deadlines"]["nomination_deadline"]["utc"] == (
        "2026-12-02T14:30:00+00:00")


def test_a_sent_time_is_stated_with_its_zone_only_when_marked_sent(desk) -> None:
    client, heads, _url = desk
    scheduler = heads["SCHEDULER"]
    path = f"{BASE}/{CONTRACT}/instructions"
    for body, code in (
        ({"status": "prepared", "sent_at": "2026-12-03T09:40:00+00:00"},
         "sent_at_only_when_sent"),
        ({"status": "sent", "sent_at": "2026-12-03T09:40:00"}, "sent_at_zone"),
        ({"status": "sent", "sent_at": "2026-12-03T11:00:00+00:00"}, "sent_at_future"),
    ):
        refused = client.post(path, headers=scheduler, json={"gas_day": "2026-12-04", **body})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == code
    # Marked as sent with no sent time: the recorded time stands in, and the reading says so.
    late = client.post(path, headers=scheduler, json={"gas_day": "2026-12-03",
                                                      "status": "sent"})
    assert late.status_code == 200, late.text
    timing = late.json()["data"]["timing"]
    assert (timing["read_against"], timing["reading"]) == ("recorded_at",
                                                           "renomination_window")
    assert timing["words"].endswith("the sent time was not stated, so the recorded time is used")

def test_cost_pass_back_and_balance_reconcile_to_the_records(desk, monkeypatch) -> None:
    client, heads, _url = desk
    _record_the_day(client, heads)
    reader = heads["REVIEWER"]

    cost = client.get(f"{BASE}/{CONTRACT}/cost?first=2026-12-04", headers=reader).json()["data"]
    assert cost["days"][0]["cost"] == {"value": "337342.50", "currency": "GBP"}
    assert cost["hand_entered"] == ["allocation", "benchmark"]
    missing = client.get(f"{BASE}/{CONTRACT}/cost?first=2026-12-05", headers=reader).json()
    assert missing["data"]["days"][0]["cost"]["reason"] == (
        "not available: benchmark for 2026-12-05 not entered")

    import eurogas_nexus.application.gas_day as gas_day

    published_day = {"day": None}
    monkeypatch.setattr(gas_day, "_published_cash_out", lambda _s, _h, day: {
        "currency": "GBP", "short_premium": 1.20, "long_discount": 0.90,
        "gas_day": published_day["day"] or day.isoformat(), "source_system": "published",
        "reference": 30.00, "long_price": 29.10, "short_price": 31.20})
    statement = client.get(f"{BASE}/{CONTRACT}/pass-back?first=2026-12-04",
                           headers=reader).json()["data"]
    amounts = {line["line"]: line["amount"] for line in statement["lines"]}
    # Capacity 1,000.00 + 375.00; overrun on the allocation 1,523,450.708 kWh/d x 3 x 0.015 p
    # = 685.55; commodity 14,023,450.708 kWh x 0.035 p = 4,908.21; imbalance 1,500 th =
    # 43.961 MWh short x 1.20 (system buy 31.20 less reference 30.00) = 52.75. Total
    # 7,021.51 GBP.
    assert amounts == {"entry_capacity": "1375.00", "overrun": "685.55",
                       "commodity_charge": "4908.21", "imbalance": "52.75"}
    assert statement["totals"] == [{"currency": "GBP", "amount": "7021.51"}]
    assert statement["complete"] is True and statement["reconciles"] is True
    working = {line["line"]: line["working"] for line in statement["lines"]}
    assert working["overrun"].startswith("allocated flow above the capacity held: 3 x (")
    assert "system buy price 31.2 less reference 30.0" in working["imbalance"]

    # Only the gas day's own published cash-out settles the line: another day's is not used,
    # and the approved assumption stands in as an estimate.
    published_day["day"] = "2026-12-02"
    monkeypatch.setattr(gas_day, "cash_out_assumption", lambda *_a: {
        "set": "cash-out", "version": 3, "currency": "GBP", "short_premium": 1.50,
        "long_discount": 0.80})
    estimate = client.get(f"{BASE}/{CONTRACT}/pass-back?first=2026-12-04",
                          headers=reader).json()["data"]
    line = next(line for line in estimate["lines"] if line["line"] == "imbalance")
    # 43.961 MWh x 1.50 = 65.94.
    assert line["amount"] == "65.94"
    assert "estimate: approved assumption cash-out v3" in line["working"]

    balance = client.get(f"{BASE}/{CONTRACT}/balance", headers=reader).json()["data"]
    tomorrow = balance["days"][1]
    assert tomorrow["beach_intake"]["unit"] == "th/d"
    # The gas day's line is the one quantity the desk expects to flow: with no re-nomination by
    # the desk, the daily contract quantity, 500,000 th/d = 14,653.6 MWh. The seller's
    # nomination (480,000 th/d) is compared with it on the checklist, not put in the balance.
    assert tomorrow["beach_intake"]["mwh"] == pytest.approx(14653.6, abs=0.1)
    assert [line["basis"] for line in tomorrow["lines"]] == ["contract_quantity"]
    assert tomorrow["state"] == "long"


def test_unknown_and_other_contracts_are_not_found(desk) -> None:
    client, heads, _url = desk
    tender = client.post("/api/route-cost/upstream-contracts", headers=heads["ANALYST"], json={
        "contract_id": "tender-1", "contract_name": "Tender", "contract_kind": "UPSTREAM_TENDER",
        "kind_terms": tender_terms(TODAY)})
    assert tender.status_code == 200
    for contract_id, code in (("nope", "contract_not_found"),
                              ("tender-1", "not_a_beach_contract")):
        answer = client.get(f"{BASE}/{contract_id}/capacity", headers=heads["REVIEWER"])
        assert answer.status_code == 404
        assert answer.json()["detail"]["code"] == code
    outside = client.post(f"{BASE}/{CONTRACT}/nominations", headers=heads["SCHEDULER"],
                          json={"gas_day": "2028-01-01", "quantity": "1"})
    assert outside.status_code == 422
    assert outside.json()["detail"]["code"] == "gas_day_outside_contract"


def test_benchmarks_import_from_the_customers_file_all_or_nothing(desk) -> None:
    client, heads, url = desk
    headers = {**heads["ANALYST"], "Content-Type": "text/csv"}
    bad = client.post(f"{BASE}/benchmarks/import?licence=public&file_name=export.csv",
                      headers=headers,
                      content="series,period,value,unit\nnbp-ma,2026-12,68.40,GBp/th\n"
                              "nbp-ma,2026-13,1,GBp/th\n")
    assert bad.status_code == 422
    assert bad.json()["detail"]["rows"][0]["row"] == 3
    good = client.post(f"{BASE}/benchmarks/import?licence=public&file_name=export.csv",
                       headers=headers,
                       content="series,period,value,unit\nnbp-ma,2026-12,68.40,GBp/th\n")
    assert good.status_code == 200, good.text
    values = client.get(f"{BASE}/benchmarks?series=nbp-ma",
                        headers=heads["REVIEWER"]).json()["data"]["values"]
    assert [(v["period"], v["value"], v["origin"]) for v in values] == [
        ("2026-12", "68.4", "import")]
    assert values[0]["source_file"].startswith("export.csv sha256:")
    with Session(create_engine(url, future=True)) as session:
        imports = session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "beach.benchmark.import").count()
        assert imports == 1


def test_templates_and_performance_read(desk) -> None:
    client, heads, _url = desk
    templates = client.get(f"{BASE}/templates", headers=heads["VIEWER"]).json()["data"]
    assert {item["key"] for item in templates["templates"]} == {
        "gb_day_ahead_premium", "continental_fixed", "gb_month_average"}
    performance = client.get(f"{BASE}/performance?first=2026-12-04&last=2026-12-04",
                             headers=heads["REVIEWER"]).json()["data"]
    day = performance["contracts"][0]["days"][0]
    reason = "not available: benchmark for 2026-12-04 not entered"
    assert day["vs_benchmark"] == {"value": None, "reason": reason}
    assert day["vs_contract_price"] == {"value": None, "reason": reason}
