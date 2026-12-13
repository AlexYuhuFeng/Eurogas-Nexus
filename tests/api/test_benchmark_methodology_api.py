"""Benchmark methodologies over HTTP: versions under four eyes, the glossary, the change notice,
the model draft and the public read a beach contract's cost uses.

The clock is pinned at 10:00 UTC on 2026-12-03. Two analysts (a maker and a checker), a
scheduler and a reviewer. Contracts and public prices are invented test fixtures; no
publisher's document or licensed value is read.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.api.routes.public import beach as beach_routes
from eurogas_nexus.api.routes.public import benchmarks as benchmark_routes
from eurogas_nexus.api.routes.public import glossary as glossary_routes
from eurogas_nexus.core.config import Settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AuditEventRecord,
    BenchmarkMethodologyRecord,
    MarketObservationRecord,
    NotificationOutboxRecord,
)
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.domain.contracts.examples import beach_terms
from tests.support.clock import freeze_module_clock

TOKEN = "test-public-api-token"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
TODAY = date(2026, 12, 3)
BASE = "/api/desk/benchmarks/methodologies"
CHANGES = "/api/portfolio/change-requests"


def _pvb_terms(series: str, product: str, averaging: str) -> dict:
    terms = beach_terms(TODAY, "continental_fixed", counterparty_id="DEMO-ESKER")
    terms["seller_name"] = "Salinas Upstream (invented)"
    terms["entry_point"] = {**terms["entry_point"], "name": "Salinas entry",
                            "key": "ES-SALINAS", "hub": "PVB"}
    terms["price_terms"] = {"basis": "index", "unit": "EUR/MWh", "premium": 0.5,
                            "index": {"index": "PVB", "product": product,
                                      "averaging": averaging}}
    terms["benchmark"] = {"series": series, "licence": "public",
                          "label": f"PVB {product.replace('_', '-')} daily price"}
    return terms


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'bench.sqlite').as_posix()}"
    Base.metadata.create_all(create_engine(url, future=True))
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    for module in (beach_routes, benchmark_routes, glossary_routes):
        freeze_module_clock(monkeypatch, module, NOW)
    heads = {}
    with Session(create_engine(url, future=True)) as session:
        for name, role in (("maker", "ANALYST"), ("checker", "ANALYST"),
                           ("scheduler", "SCHEDULER"), ("reviewer", "REVIEWER")):
            row = create_identity_principal(session, name=name, display_name=name, role=role,
                                            data_scopes=["*"])
            _key, bearer = create_identity_api_key(session, row.principal_id,
                                                   display_name="bench", scopes=["*"])
            heads[name] = {"X-Eurogas-Api-Key": TOKEN, "X-Eurogas-Identity": bearer}
        session.commit()
    client = TestClient(create_app(Settings(api_profile="release")))
    for contract_id, name, terms in (
        ("beach-brack", "Brackwater beach", beach_terms(TODAY, "gb_month_average")),
        ("beach-salinas-da", "Salinas day-ahead", _pvb_terms("pvb-da", "day_ahead",
                                                             "delivery_day")),
        ("beach-salinas-ma", "Salinas month-ahead", _pvb_terms("pvb-ma", "month_ahead",
                                                               "month_before_delivery")),
    ):
        made = client.post("/api/route-cost/upstream-contracts", headers=heads["maker"], json={
            "contract_id": contract_id, "contract_name": name,
            "contract_kind": "BEACH_SUPPLY", "kind_terms": terms})
        assert made.status_code == 200, made.text
    return client, heads, url


def _version(**changes) -> dict:
    body = {
        "label": "NBP month-ahead settlement", "hub": "NBP", "product": "month_ahead",
        "averaging": "month_before_delivery", "licence": "public", "unit": "GBp/th",
        "value_rule_en": "A delivery month takes the average of the month-ahead settlement "
                         "prices for that month over the trading days of the month before it.",
        "value_rule_zh_cn": "交付月取其前一个月各交易日该月份月前结算价的平均值。",
        "definition_en": "The settlement price of the front-month NBP contract on each trading "
                         "day, in pence per therm. No public source of it is held: values are "
                         "typed by hand or imported.",
        "definition_zh_cn": "NBP 近月合约每个交易日的结算价（便士/撒姆）。未持有其公开来源："
                            "数值由人工录入或导入。",
        "reference": "Settlement procedure, edition of 1 November 2026, section 4",
        "effective_from": "2026-12-01",
        "change_reason": "The settlement procedure was revised",
    }
    return {**body, **changes}


def _observe(session, product: str, price_day: date, delivery: date, price: float,
             tenor: str) -> None:
    start = datetime.combine(delivery, datetime.min.time(), tzinfo=UTC) + timedelta(hours=5)
    session.add(MarketObservationRecord(
        observation_id=f"test-{product}-{price_day}-{delivery}".replace(" ", "-"),
        market_venue="TEST", product=product, price=price, unit="EUR/MWh", currency="EUR",
        period_start_utc=start, period_end_utc=start + timedelta(days=1),
        observed_at_utc=datetime.combine(price_day, datetime.min.time(), tzinfo=UTC)
        + timedelta(hours=17),
        source_system="PUBLIC_TEST", source_reference=f"test:{product}",
        source_record_id=price_day.isoformat(), freshness="daily", quality_score=1.0,
        research_only=False,
        metadata_json={"public_price": True, "simulated": False, "tenor": tenor,
                       "price_day": price_day.isoformat()},
    ))


def test_a_reviewer_and_a_scheduler_read_and_never_record(desk) -> None:
    client, heads, _url = desk
    for name in ("reviewer", "scheduler"):
        assert client.get(BASE, headers=heads[name]).status_code == 200
        refused = client.put(f"{BASE}/nbp-ma-settlement", json=_version(), headers=heads[name])
        assert refused.status_code == 403, (name, refused.text)
        assert refused.json()["detail"]["permission"] == "portfolio.write"
        drafted = client.post(f"{BASE}/pvb-da/draft", headers=heads[name],
                              json={"notice": "From 1 May 2027 the day-ahead price changes."})
        assert drafted.status_code == 403


def test_a_version_waits_for_a_second_person_then_is_announced_and_in_the_glossary(
        desk) -> None:
    client, heads, url = desk
    listed = client.get(BASE, headers=heads["reviewer"]).json()["data"]["series"]
    shipped = {row["series"]: row for row in listed}
    assert shipped["nbp-ma-settlement"]["in_force"]["shipped_baseline"] is True
    assert shipped["nbp-da-assessment"]["licence"] == "licensed"

    proposed = client.put(f"{BASE}/nbp-ma-settlement", json=_version(), headers=heads["maker"])
    assert proposed.status_code == 202, proposed.text
    change = proposed.json()["data"]["change"]
    assert change["label"] == "Benchmark methodology"
    assert {item["field"] for item in proposed.json()["data"]["changes"]} == {
        "reference", "effective_from"}
    # Nothing is in force until a second person approves; the proposer cannot.
    own = client.post(f"{CHANGES}/{change['change_id']}/approve", headers=heads["maker"])
    assert own.status_code == 403 and own.json()["detail"]["code"] == "four_eyes_required"
    assert client.post(f"{CHANGES}/{change['change_id']}/approve",
                       headers=heads["reviewer"]).status_code == 403
    approved = client.post(f"{CHANGES}/{change['change_id']}/approve", headers=heads["checker"])
    assert approved.status_code == 200, approved.text

    read = client.get(f"{BASE}/nbp-ma-settlement", headers=heads["reviewer"]).json()["data"]
    assert read["in_force"]["version"] == 1
    assert read["in_force"]["approved_by"] is not None
    assert [row["version"] for row in read["versions"]] == [1, 0]
    (contract,) = read["contracts"]
    assert contract["contract_id"] == "beach-brack" and contract["fits"] == []
    # The contract started on 2026-12-01, the day version 1 took effect.
    assert contract["version_at_start"] == 1 and contract["changed_since_start"] is False

    with Session(create_engine(url, future=True)) as session:
        (row,) = session.query(BenchmarkMethodologyRecord).all()
        assert (row.series, row.version, row.change_id) == (
            "nbp-ma-settlement", 1, change["change_id"])
        actions = sorted(event.action for event in session.query(AuditEventRecord).filter(
            AuditEventRecord.resource == "benchmark_methodology:nbp-ma-settlement").all())
        assert actions == ["change_request.approve", "change_request.propose",
                           "desk.benchmark_methodology.update"]
        (notice,) = session.query(NotificationOutboxRecord).all()
        assert notice.category == "source" and notice.severity == "info"
        assert notice.title == "Benchmark methodology changed: NBP month-ahead settlement"
        assert "1 contract(s)" in notice.body and "effective from: 2000-01-01 -> 2026-12-01" \
            in notice.body

    terms = client.get("/api/glossary?category=benchmark", headers=heads["reviewer"]).json()
    by_id = {term["term_id"]: term for term in terms["data"]}
    assert set(by_id) == {"benchmark-nbp-da-assessment", "benchmark-nbp-ma-settlement",
                          "benchmark-pvb-da", "benchmark-pvb-ma"}
    assert by_id["benchmark-nbp-ma-settlement"]["source_refs"][0].startswith(
        "version 1, in force from 2026-12-01, recorded by")
    assert by_id["benchmark-pvb-da"]["source_refs"][0] == "shipped baseline"

    again = client.put(f"{BASE}/nbp-ma-settlement", json=_version(), headers=heads["maker"])
    assert again.status_code == 422
    assert again.json()["detail"]["code"] == "methodology_unchanged"


def test_a_material_change_is_a_warning_and_a_bad_version_is_refused(desk) -> None:
    client, heads, url = desk
    bad = client.put(f"{BASE}/pvb-da", headers=heads["maker"], json=_version(
        label="PVB day-ahead daily price", hub="PVB", product="day_ahead",
        averaging="delivery_day", unit="GBp/th"))
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "methodology_not_read"
    licensed = client.put(f"{BASE}/nbp-da-assessment", headers=heads["maker"], json=_version(
        label="NBP day-ahead assessment", product="day_ahead", averaging="delivery_day",
        licence="licensed", public_source={"product": "NBP day-ahead", "tenor": "day-ahead"}))
    assert licensed.status_code == 422

    proposed = client.put(f"{BASE}/pvb-ma", headers=heads["maker"], json=_version(
        label="PVB month-ahead daily price", hub="PVB", unit="EUR/MWh",
        averaging="delivery_month", effective_from="2027-01-01",
        public_source={"product": "PVB month-ahead", "tenor": "month-ahead"}))
    assert proposed.status_code == 202, proposed.text
    change_id = proposed.json()["data"]["change"]["change_id"]
    assert client.post(f"{CHANGES}/{change_id}/approve",
                       headers=heads["checker"]).status_code == 200
    with Session(create_engine(url, future=True)) as session:
        (notice,) = session.query(NotificationOutboxRecord).all()
        assert notice.severity == "warning"
        assert "This changes how a period's value is formed (averaging, value_rule_en)" \
            in notice.body
    # The contract priced on the month before delivery no longer fits the new version, but the
    # new version is in force only from 2027-01-01.
    read = client.get(f"{BASE}/pvb-ma", headers=heads["maker"]).json()["data"]
    assert read["in_force"]["version"] == 0
    assert read["versions"][0]["version"] == 1


def test_a_public_series_is_read_from_held_prices_and_a_licensed_one_never(desk) -> None:
    client, heads, url = desk
    with Session(create_engine(url, future=True)) as session:
        _observe(session, "PVB day-ahead", date(2026, 12, 3), date(2026, 12, 4), 31.10,
                 "day-ahead")
        for day in range(2, 31):
            traded = date(2026, 11, day)
            if traded.weekday() < 5 and day <= 20:
                _observe(session, "PVB month-ahead", traded, date(2026, 12, 1),
                         30.0 + day % 3, "month-ahead")
        session.commit()
    reader = heads["reviewer"]
    day_ahead = client.get("/api/desk/beach/beach-salinas-da/cost?first=2026-12-04",
                           headers=reader).json()["data"]
    price = day_ahead["days"][0]["price"]
    assert price["value"] == "31.6"
    (benchmark,) = [item for item in day_ahead["days"][0]["inputs"]
                    if item["name"] == "benchmark"]
    assert benchmark["source"].startswith(
        "PVB day-ahead daily price: read from public prices held under consent, PVB day-ahead "
        "daily price for 2026-12-04, traded 2026-12-03 (methodology version 0)")
    assert benchmark["hand_entered"] is False
    assert day_ahead["hand_entered"] == []

    # The month before delivery is not over in the held prices (closes to 20 November).
    running = client.get("/api/desk/beach/beach-salinas-ma/cost?first=2026-12-04",
                         headers=reader).json()["data"]
    assert running["days"][0]["price"]["value"] is None
    assert running["period"]["reason"].startswith(
        "not available: the month before delivery (2026-11) is not over")
    with Session(create_engine(url, future=True)) as session:
        for day in range(23, 31):
            traded = date(2026, 11, day)
            if traded.weekday() < 5:
                _observe(session, "PVB month-ahead", traded, date(2026, 12, 1),
                         30.0 + day % 3, "month-ahead")
        _observe(session, "PVB month-ahead", date(2026, 12, 1), date(2027, 1, 1), 33.0,
                 "month-ahead")
        session.commit()
    done = client.get("/api/desk/beach/beach-salinas-ma/cost?first=2026-12-04",
                      headers=reader).json()["data"]
    (benchmark,) = [item for item in done["days"][0]["inputs"] if item["name"] == "benchmark"]
    assert "average of 21 PVB month-ahead daily price close(s) for 2026-12" in \
        benchmark["source"]
    assert benchmark["value"] == "30.952381"

    # A licensed series is never read from held prices, whatever the store holds.
    with Session(create_engine(url, future=True)) as session:
        _observe(session, "NBP day-ahead", date(2026, 12, 3), date(2026, 12, 4), 70.0,
                 "day-ahead")
        session.commit()
    licensed = client.post("/api/route-cost/upstream-contracts", headers=heads["maker"], json={
        "contract_id": "beach-esker", "contract_name": "Esker beach",
        "contract_kind": "BEACH_SUPPLY", "kind_terms": beach_terms(TODAY)})
    assert licensed.status_code == 200
    esker = client.get("/api/desk/beach/beach-esker/cost?first=2026-12-04",
                       headers=reader).json()["data"]
    assert esker["days"][0]["price"]["value"] is None
    assert esker["period"]["reason"] == (
        "not available: benchmark for 2026-12-04 not entered")


def test_the_model_drafts_from_a_notice_and_nothing_is_stored(desk, monkeypatch) -> None:
    client, heads, url = desk
    from eurogas_nexus.api.routes.public import explain

    notice = ("Methodology update, Northfield Price Services, 2 November 2026. From 1 January "
              "2027 the monthly index for a delivery month is calculated as the average of the "
              "daily prices over the delivery month itself.")
    off = client.post(f"{BASE}/pvb-ma/draft", headers=heads["maker"], json={"notice": notice})
    assert off.status_code == 200 and off.json()["data"]["ai"] == "off"
    assert off.json()["meta"]["warnings"] == [
        "The model was not used: no proposal. Record the version by hand."]

    reply = ('{"changes":[{"field":"averaging","value":"delivery_month","quote":"the monthly '
             'index for a delivery month is calculated as the average of the daily prices over '
             'the delivery month itself"},{"field":"effective_from","value":"2027-01-01",'
             '"quote":"From 1 January 2027"},{"field":"licence","value":"licensed","quote":'
             '"Methodology update, Northfield Price Services"}]}')
    monkeypatch.setattr(explain, "_model_for", lambda *a, **k: (lambda messages: reply))
    drafted = client.post(f"{BASE}/pvb-ma/draft", headers=heads["maker"],
                          json={"notice": notice}).json()["data"]
    assert drafted["ai"] == "used" and drafted["version_read"] == 0
    assert [change["field"] for change in drafted["changes"]] == ["averaging", "effective_from"]
    assert drafted["set_aside"] == [{"field": "licence",
                                     "reason": "not a field the model may propose"}]
    assert drafted["proposed"]["averaging"] == "delivery_month"

    # The person records the proposal as a version; the notice's hash goes with it.
    proposed = client.put(f"{BASE}/pvb-ma", headers=heads["maker"], json={
        **{key: value for key, value in drafted["proposed"].items()
           if key not in {"schema", "series"}},
        "notice_sha256": drafted["notice_sha256"], "model_drafted": True,
        "change_reason": "Publisher's notice of 2 November 2026"})
    assert proposed.status_code == 202, proposed.text
    change_id = proposed.json()["data"]["change"]["change_id"]
    assert client.post(f"{CHANGES}/{change_id}/approve",
                       headers=heads["checker"]).status_code == 200
    with Session(create_engine(url, future=True)) as session:
        (row,) = session.query(BenchmarkMethodologyRecord).all()
        assert row.model_drafted is True and row.notice_sha256 == drafted["notice_sha256"]
        assert notice not in str(row.body_json)
        audits = [event for event in session.query(AuditEventRecord).all()
                  if event.action == "ai.benchmark_methodology_draft"]
        assert [event.outcome for event in audits] == [
            "none; ai=off; kept=0; set_aside=0", "model; ai=used; kept=2; set_aside=1"]
