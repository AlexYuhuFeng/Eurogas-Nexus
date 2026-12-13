"""Credit exposure and trader mandates over the position ladder's legs and marks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AuditEventRecord,
    MarketEventRecord,
    MarketObservationRecord,
    ScreenOrderObservationRecord,
    UpstreamResourceContractRecord,
)
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)

PUBLIC_TOKEN = "test-public-api-token"


def _setup(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'risk.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    now = datetime.now(UTC)
    month_start = (now.replace(day=1) + timedelta(days=32)).replace(
        day=1, hour=5, minute=0, second=0, microsecond=0
    )
    month_end = (month_start + timedelta(days=32)).replace(day=1)
    who = {}
    with Session(engine) as session:
        for name, role in (
            ("analyst", "ANALYST"),
            ("risk", "REVIEWER"),
            ("jdoe", "REVIEWER"),
            # P-17: the second person who approves a risk change, and one on the desk.
            ("checker", "REVIEWER"),
            ("desk2", "ANALYST"),
        ):
            row = create_identity_principal(
                session, name=name, display_name=name, role=role, data_scopes=["*"]
            )
            _key, bearer = create_identity_api_key(
                session, row.principal_id, display_name="t", scopes=["*"]
            )
            who[name] = {
                "X-Eurogas-Api-Key": PUBLIC_TOKEN,
                "X-Eurogas-Identity": bearer,
                "principal": row.principal_id,
            }
        session.add(
            UpstreamResourceContractRecord(
                contract_id="nbp-supply",
                contract_name="NBP supply",
                resource_type="PIPELINE_IMPORT",
                delivery_point_name="NBP",
                gas_year=f"{now.year - 1}+",
                delivery_quantity_mwh_per_day=1_000.0,
                contract_price_gbp_mwh=30.0,
                settlement_frequency="monthly",
                upstream_payment_lag_days=20,
                screen_sale_cash_lag_days=1,
                delivery_tolerance_pct=2.0,
                nomination_tolerance_pct=1.0,
                tolerance_risk_allowance_gbp_mwh=None,
                annual_financing_rate_pct=5.0,
                owned_entry_capacity_mwh_per_day=None,
                owned_exit_capacity_mwh_per_day=None,
                allowed_exit_points=["NBP"],
                eligible_sale_modes=["LOCAL_MARKET_SALE"],
                notes=None,
                book_id="uk-phys",
                created_at_utc=now,
                updated_at_utc=now,
            )
        )
        for oid, provider, account in (
            ("hedge-1", "ICE_OCM", "jdoe"),
            ("etrm-1", "ETRM", "Centrica plc"),
        ):
            session.add(
                ScreenOrderObservationRecord(
                    order_observation_id=oid,
                    provider_id=provider,
                    venue="ICE",
                    account_label=account,
                    external_order_id=oid,
                    side="SELL",
                    order_type="LIMIT",
                    hub="NBP",
                    product="M+1",
                    contract_code="NBP-M1",
                    delivery_start_utc=month_start,
                    delivery_end_utc=month_start + timedelta(days=30),
                    price=32.0,
                    currency="GBP",
                    unit="GBP/MWh",
                    quantity_mwh=18_000,
                    filled_quantity_mwh=18_000,
                    remaining_quantity_mwh=0,
                    status="FILLED",
                    observed_at_utc=now,
                    source_system="fixture",
                    source_reference="fixture",
                    linked_strategy_id=None,
                    # The screen hedge is the ETRM's hedge of the NBP supply contract.
                    linked_resource_id="nbp-supply" if oid == "hedge-1" else None,
                    research_only=True,
                    human_review_required=True,
                )
            )
        for day in range(30):
            session.add(
                MarketObservationRecord(
                    observation_id=f"nbp-{day}",
                    market_venue="ICE",
                    product="NBP month-ahead",
                    price=35.0,
                    unit="GBP/MWh",
                    currency="GBP",
                    period_start_utc=month_start,
                    period_end_utc=month_end,
                    observed_at_utc=now - timedelta(days=30 - day),
                    source_system="ICE_OCM",
                    source_reference=f"nbp:{day}",
                    freshness="end_of_day",
                    quality_score=0.9,
                    research_only=True,
                    metadata_json={"hub": "NBP", "tenor": "month-ahead"},
                )
            )
        session.commit()
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    return engine, who


def _h(who, name):
    return {k: v for k, v in who[name].items() if k != "principal"}


def _approved(client, who, proposed, approver="checker"):
    """P-17: a change is proposed (202) and takes effect when a second person approves it."""

    assert proposed.status_code == 202, proposed.text
    data = proposed.json()["data"]
    assert data["pending_approval"] is True
    change_id = data["change"]["change_id"]
    approved = client.post(
        f"/api/portfolio/change-requests/{change_id}/approve", headers=_h(who, approver)
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["state"] == "approved"
    return data


def _quote_rest_of_gas_year(engine, price: float) -> None:
    """A balance-of-month and a strip to the end of the gas year, so every remaining month of
    the evergreen supply has a curve mark (an unquoted month is not available, not flat)."""

    from eurogas_nexus.domain.risk.limits import gas_year_end

    now = datetime.now(UTC)
    today = now.replace(hour=5, minute=0, second=0, microsecond=0)
    current_month = today.replace(day=1)
    next_month = (current_month + timedelta(days=32)).replace(day=1)
    after = (next_month + timedelta(days=32)).replace(day=1)
    end = datetime.combine(gas_year_end(now.date()) + timedelta(days=1), today.timetz())
    observed_at = now - timedelta(days=1)
    with Session(engine) as session:
        for key, first, last in (("cur", current_month, next_month), ("strip", after, end)):
            if last <= first:
                continue
            session.add(
                MarketObservationRecord(
                    observation_id=f"nbp-{key}", market_venue="ICE", product=f"NBP {key}",
                    price=price, unit="GBP/MWh", currency="GBP", period_start_utc=first,
                    period_end_utc=last, observed_at_utc=observed_at,
                    source_system="ICE_OCM", source_reference=f"nbp:{key}",
                    freshness="end_of_day", quality_score=0.9, research_only=True,
                    metadata_json={"hub": "NBP", "tenor": key},
                )
            )
        session.commit()


def _import(engine, contract_id: str, text: str):
    """Risk's credit lines and mandates arrive from the ETRM by file import.

    Owner decision, 4 Dec 2026.
    """

    from eurogas_nexus.application.import_contracts import run_import

    with Session(engine) as session:
        report = run_import(contract_id, text, system="ETRM", session=session, commit=True)
        session.commit()
    assert not report.file_refused, report
    return report


LINE_FILE = (
    "counterparty_id,name,aliases,legal_entity,limit_amount,currency,collateral_amount,"
    "contract_ids,receivable_days\n"
    "CNA,Centrica plc,CENTRICA,EGN-UK,1000000,GBP,0,nbp-supply,35\n"
)


def test_credit_lines_and_mandates_come_from_the_etrm_and_are_measured(tmp_path, monkeypatch):
    engine, who = _setup(tmp_path, monkeypatch)
    _quote_rest_of_gas_year(engine, 35.0)
    client = TestClient(create_app())
    # Nobody sets a line in the product, risk included: the ETRM import does.
    line = {"name": "Centrica plc", "limit_amount": 1_000_000, "currency": "GBP"}
    for name in ("analyst", "risk"):
        gone = client.put("/api/portfolio/credit-lines/CNA", json=line, headers=_h(who, name))
        assert gone.status_code in (404, 405), (name, gone.status_code)
    assert _import(engine, "etrm.credit_lines.v1", LINE_FILE).created == 1

    exposure = client.get("/api/portfolio/credit-exposure", headers=_h(who, "analyst"))
    assert exposure.status_code == 200, exposure.text
    data = exposure.json()["data"]
    assert data["last_import_at_utc"]
    (row,) = data["rows"]
    assert row["counterparty"] == "Centrica plc" and row["legs"] == 2
    assert row["provenance"]["from_etrm"] is True
    assert row["provenance"]["set_by"] == "import:ETRM"
    # Supply bought at 30 against a 35 mark is in our favour; the ETRM sale at 32 is not;
    # netted, the replacement exposure is the supply's gain less the sale's loss.
    assert row["replacement_exposure"] > 0
    assert row["status"] in {"ok", "watch", "breach"}
    assert row["net_exposure"] == row["replacement_exposure"] + row["receivable_exposure"]

    mandate = {
        "trader": "jdoe",
        "display_name": "J. Doe",
        "hubs": ["ttf"],
        "max_net_mwh_per_month": 10_000,
        "max_tenor_months": 12,
    }
    gone = client.put("/api/portfolio/trader-mandates/M1", json=mandate, headers=_h(who, "risk"))
    assert gone.status_code in (404, 405)
    # The trader is the account label on the trader's screen trades.
    _import(
        engine,
        "etrm.trader_mandates.v1",
        "mandate_id,trader,display_name,hubs,max_net_mwh_per_month,max_tenor_months\n"
        "M1,jdoe,J. Doe,ttf,10000,12\n",
    )
    usage = client.get("/api/portfolio/mandate-usage", headers=_h(who, "analyst")).json()
    assert usage["data"]["last_import_at_utc"]
    (mrow,) = usage["data"]["rows"]
    assert mrow["status"] == "breach" and mrow["legs"] == 1
    assert "NBP is outside" in mrow["breaches"] and "over 10,000 MWh" in mrow["breaches"]
    assert mrow["provenance"]["from_etrm"] is True

    pdf = client.get("/api/portfolio/mandate-usage?format=pdf", headers=_h(who, "analyst"))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    xlsx = client.get("/api/portfolio/credit-exposure?format=xlsx", headers=_h(who, "analyst"))
    assert xlsx.status_code == 200 and xlsx.content.startswith(b"PK")

    with Session(engine) as session:
        actions = {e.action for e in session.query(AuditEventRecord).all()}
    assert {"risk.credit_line.import", "risk.mandate.import"} <= actions
    assert not {"risk.credit_line.update", "risk.mandate.update"} & actions


def test_delivery_performance_reads_allocations_for_visible_contracts(tmp_path, monkeypatch):
    from datetime import date

    from eurogas_nexus.db.models import ContractDeliveryRecord

    engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    empty = client.get("/api/contracts/delivery-performance", headers=_h(who, "analyst"))
    assert empty.status_code == 200 and empty.json()["data"]["rows"] == []
    assert "import_contract_deliveries" in empty.json()["meta"]["warnings"][0]
    today = date.today()
    with Session(engine) as session:
        for i in range(1, 21):
            session.add(
                ContractDeliveryRecord(
                    contract_id="nbp-supply",
                    gas_day=today - timedelta(days=i),
                    nominated_mwh=1_000.0,
                    allocated_mwh=900.0 if i % 2 else 1_000.0,
                    tso="National Gas",
                    point="Bacton",
                    source_system="NATIONAL_GAS",
                    source_reference="t",
                    updated_at_utc=datetime.now(UTC),
                )
            )
        session.commit()
    body = client.get(
        "/api/contracts/delivery-performance?contract_id=nbp-supply", headers=_h(who, "analyst")
    ).json()["data"]
    (row,) = body["rows"]
    assert row["short_days"] == 10 and row["imbalance_mwh"] == 1_000.0
    assert row["tso"] == "National Gas" and len(body["series"]) == 20
    xlsx = client.get("/api/contracts/delivery-performance?format=xlsx", headers=_h(who, "analyst"))
    assert xlsx.status_code == 200 and xlsx.content.startswith(b"PK")


def test_lng_cargo_bid_prices_each_terminal_from_the_curve(tmp_path, monkeypatch):
    _engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    terms = {
        "name": "Isle of Grain",
        "country": "GB",
        "hub": "nbp",
        "regas_tariff_per_mwh": 1.0,
        "fuel_retention_pct": 1.0,
        "port_costs_per_cargo": 50_000,
        "source_note": "firm's capacity contract, 2026 tariff schedule",
    }
    saved = client.put(
        "/api/portfolio/lng-terminal-terms/grain", json=terms, headers=_h(who, "analyst")
    )
    _approved(client, who, saved, approver="desk2")
    listed = client.get("/api/portfolio/lng-terminal-terms", headers=_h(who, "analyst")).json()
    assert listed["data"]["rows"][0]["currency"] == "GBP"
    nxt = (datetime.now(UTC).replace(day=1) + timedelta(days=32)).strftime("%Y-%m")
    bid = client.post(
        "/api/portfolio/lng-cargo-bid",
        json={"cargo_mmbtu": 3_400_000, "arrival_month": nxt, "ranking_currency": "GBP"},
        headers=_h(who, "analyst"),
    )
    assert bid.status_code == 200, bid.text
    data = bid.json()["data"]
    (row,) = data["rows"]
    assert row["hub_mark"] == 35.0 and row["max_bid_per_mwh"] < 35.0
    assert data["regions"][0]["country"] == "GB"
    assert data["cargo_mwh"] == round(3_400_000 * 0.29307107, 1)
    both = client.post(
        "/api/portfolio/lng-cargo-bid",
        json={"cargo_mwh": 1, "cargo_mmbtu": 1, "arrival_month": nxt},
        headers=_h(who, "analyst"),
    )
    assert both.status_code == 422


def test_contract_intake_returns_a_draft_and_audits_only_the_digest(tmp_path, monkeypatch):
    from eurogas_nexus.core.report_files import pdf_bytes

    engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    pdf = pdf_bytes(
        [
            {"Clause": "Contract Reference: SUP-77"},
            {"Clause": "Seller: Centrica plc"},
            {"Clause": "Delivery Point: NBP"},
            {"Clause": "Daily Contract Quantity: 10,000 MWh/d"},
        ],
        title="Confirmation",
    )
    headers = {**_h(who, "analyst"), "Content-Type": "application/pdf"}
    response = client.post(
        "/api/contracts/intake?file_name=SUP-77.pdf", content=pdf, headers=headers
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["record"]["contract_id"] == "SUP-77"
    assert data["record"]["delivery_quantity_mwh_per_day"] == 10_000
    assert data["record"]["document_status"] == "PDF_EXTRACTED_REVIEW_REQUIRED"
    assert len(data["sha256"]) == 64
    bad = client.post("/api/contracts/intake", content=b"not a pdf", headers=headers)
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "pdf_unreadable"
    with Session(engine) as session:
        events = [
            e for e in session.query(AuditEventRecord).all() if e.action == "contract.intake.read"
        ]
    assert len(events) == 1 and data["sha256"] in events[0].detail


def test_retiring_a_contract_takes_it_out_of_positions_and_keeps_history(tmp_path, monkeypatch):
    engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    headers = _h(who, "analyst")
    (contract,) = client.get("/api/route-cost/upstream-contracts", headers=headers).json()["data"]
    assert contract["retired_at_utc"] is None
    ladder = client.get("/api/portfolio/position-ladder?months=3", headers=headers).json()
    assert ladder["data"]["legs"]["physical"] == 1

    path = "/api/route-cost/upstream-contracts/nbp-supply"
    stale = client.post(
        f"{path}/retire",
        json={"reason": "terminated", "expected_edit_token": "0" * 64},
        headers=headers,
    )
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "contract_edit_conflict"
    short = client.post(
        f"{path}/retire", json={"reason": "x", "expected_edit_token": "0" * 64}, headers=headers
    )
    assert short.status_code == 422
    retired = client.post(
        f"{path}/retire",
        json={
            "reason": "Supply agreement terminated by mutual consent",
            "expected_edit_token": contract["edit_token"],
        },
        headers=headers,
    )
    assert retired.status_code == 200, retired.text
    assert retired.json()["data"]["retired_by"] == who["analyst"]["principal"]
    assert client.get("/api/route-cost/upstream-contracts", headers=headers).json()["data"] == []
    listed = client.get(
        "/api/route-cost/upstream-contracts?include_retired=true", headers=headers
    ).json()["data"]
    assert listed[0]["retire_reason"].startswith("Supply agreement")
    # The person is named, not their principal id.
    assert listed[0]["retired_by_name"] != listed[0]["retired_by"]
    ladder = client.get("/api/portfolio/position-ladder?months=3", headers=headers).json()
    assert ladder["data"]["legs"]["physical"] == 0
    again = client.post(
        f"{path}/retire",
        json={"reason": "again", "expected_edit_token": listed[0]["edit_token"]},
        headers=headers,
    )
    assert again.json()["detail"]["code"] == "contract_already_retired"
    back = client.post(
        f"{path}/reinstate",
        json={"reason": "Agreement restored", "expected_edit_token": listed[0]["edit_token"]},
        headers=headers,
    )
    assert back.status_code == 200 and back.json()["data"]["retired_at_utc"] is None
    with Session(engine) as session:
        actions = [e.action for e in session.query(AuditEventRecord).all()]
    assert "contract.retire" in actions and "contract.reinstate" in actions


def test_sell_down_plan_uses_measured_delivery_and_falls_back_to_tolerance(tmp_path, monkeypatch):
    from datetime import date

    from eurogas_nexus.db.models import ContractDeliveryRecord

    engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    body = {
        "hub": "NBP",
        "da_price": 34.0,
        "wd_expected_price": 33.8,
        "short_penalty_per_mwh": 2.0,
        "long_discount_per_mwh": 0.3,
    }
    first = client.post("/api/portfolio/sell-down-plan", json=body, headers=_h(who, "analyst"))
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["volatility_basis"].startswith("contract nomination tolerance")
    assert data["sell_day_ahead_mwh"] < 1_000 and data["keep_within_day_mwh"] > 0
    with Session(engine) as session:
        for i in range(1, 31):
            session.add(
                ContractDeliveryRecord(
                    contract_id="nbp-supply",
                    gas_day=date.today() - timedelta(days=i),
                    nominated_mwh=1_000.0,
                    allocated_mwh=1_000.0 - (50.0 if i % 2 else -50.0),
                    tso=None,
                    point=None,
                    source_system="T",
                    source_reference="t",
                    updated_at_utc=datetime.now(UTC),
                )
            )
        session.commit()
    measured = client.post(
        "/api/portfolio/sell-down-plan", json=body, headers=_h(who, "analyst")
    ).json()["data"]
    assert measured["volatility_basis"] == "measured over 30 gas days"
    assert measured["supply_stdev_mwh"] == 50
    none = client.post(
        "/api/portfolio/sell-down-plan", json={**body, "hub": "TTF"}, headers=_h(who, "analyst")
    )
    assert none.status_code == 422 and none.json()["detail"]["code"] == "no_supply_at_hub"
    # The desk enters NBP in p/th (AGENTS rule 17); the same plan in p/th agrees with GBP/MWh.
    from eurogas_nexus.domain.market.units import convert_price

    in_pth = {
        **body,
        "price_unit": "p/th",
        **{
            name: round(convert_price(body[name], "GBP/MWh", "GBp/th"), 6)
            for name in ("da_price", "wd_expected_price", "short_penalty_per_mwh",
                         "long_discount_per_mwh")
        },
    }
    native = client.post(
        "/api/portfolio/sell-down-plan", json=in_pth, headers=_h(who, "analyst")
    ).json()["data"]
    assert native["sell_day_ahead_mwh"] == measured["sell_day_ahead_mwh"]
    wrong = client.post(
        "/api/portfolio/sell-down-plan",
        json={**body, "price_unit": "EUR/MWh"},
        headers=_h(who, "analyst"),
    )
    assert wrong.status_code == 422 and wrong.json()["detail"]["code"] == "price_unit_invalid"


def test_risk_approves_a_hedge_band_per_deal(tmp_path, monkeypatch):
    _engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    path = "/api/portfolio/hedge-approvals/nbp-supply"
    band = {"max_hedge_ratio_pct": 50, "approval_ref": "CC-2026-41"}
    refused = client.put(path, json=band, headers=_h(who, "analyst"))
    assert refused.status_code == 403  # the trader does not approve their own hedge band
    inverted = {"min_hedge_ratio_pct": 60, "max_hedge_ratio_pct": 50}
    assert client.put(path, json=inverted, headers=_h(who, "risk")).status_code == 422
    saved = client.put(path, json=band, headers=_h(who, "risk"))
    _approved(client, who, saved)
    # Risk reads the approvable contracts here (no commercial terms), not the library.
    read = client.get("/api/portfolio/hedge-approvals", headers=_h(who, "risk"))
    assert read.status_code == 200
    assert read.json()["data"]["contracts"] == [
        {"contract_id": "nbp-supply", "contract_name": "NBP supply", "hub": "NBP"}
    ]
    rows = client.get("/api/portfolio/hedge-approvals", headers=_h(who, "analyst")).json()
    (row,) = rows["data"]["rows"]
    assert row["contract_name"] == "NBP supply"
    assert row["approval_ref"] == "CC-2026-41" and row["linked_trades"] == 1
    # 18,000 MWh sold next month against 1,000 MWh/d: about 60 %, over the 50 % band.
    first = next(month for month in row["months"] if month["hedged_mwh"])
    assert 55 <= first["hedge_pct"] <= 62
    assert row["status"] == "breach" and "over the approved 50%" in row["breaches"][0]
    raised = client.put(path, json={**band, "max_hedge_ratio_pct": 80}, headers=_h(who, "risk"))
    _approved(client, who, raised)
    again = client.get("/api/portfolio/hedge-approvals", headers=_h(who, "analyst")).json()
    assert again["data"]["rows"][0]["status"] == "ok"
    # M5b: each band change is a contract change for the opportunities that read the deal,
    # published in the same transaction, with a digest and no figure.
    with Session(_engine) as session:
        events = (
            session.query(MarketEventRecord)
            .filter(MarketEventRecord.subject_key == "contract:nbp-supply")
            .order_by(MarketEventRecord.revision)
            .all()
        )
    assert [event.revision for event in events] == [1, 2]
    assert all(event.event_type == "contract.changed" for event in events)
    assert set(events[-1].payload_json) == {"contract_id", "retired", "terms_digest"}


def test_daily_balance_shows_what_is_left_to_sell_each_gas_day(tmp_path, monkeypatch):
    _engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    response = client.get(
        "/api/portfolio/daily-balance?hub=NBP&days=31&long_discount_per_mwh=0.5"
        "&short_premium_per_mwh=1.5",
        headers=_h(who, "analyst"),
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["currency"] == "GBP" and data["contracts"] == ["nbp-supply"]
    today = data["days"][0]
    # No trade delivers today: the whole 1,000 MWh of supply is still to sell.
    assert today["supply"] == 1_000 and today["residual_mwh"] == 1_000
    assert today["state"] == "long" and today["cash_out_cost"] == 500.0
    next_month = [day for day in data["days"] if day["exchange_sold"] or day["bilateral_sold"]]
    for day in next_month:
        # 600 MWh a day sold on screen and 600 bilaterally against 1,000 of supply: short 200.
        assert day["exchange_sold"] == 600 and day["bilateral_sold"] == 600
        assert day["residual_mwh"] == -200 and day["cash_out_cost"] == 300.0
    # QA-T-07: the rates given are entered by hand and labelled so; the lines are the gas
    # day's own, so the residual is their net.
    assert today["cash_out"]["basis"] == "entered" and today["cash_out"]["rate"] == 0.5
    assert today["cash_out"]["assumption_set"] == "entered by hand"
    assert data["definition"] == "gas_day" and data["delivery_ratio_applied"] is False
    assert [line["ref"] for line in today["lines"]] == ["contract:nbp-supply"]
    assert today["physical_in_mwh"] - today["physical_out_mwh"] == today["supply"]
    # Without rates nothing is assumed in the client or the server: the approved set, or
    # "missing" with no figure.
    plain = client.get("/api/portfolio/daily-balance?hub=NBP&days=3",
                       headers=_h(who, "analyst")).json()["data"]["days"][0]
    assert plain["cash_out"]["basis"] in {"assumption", "missing"}
    if plain["cash_out"]["basis"] == "missing":
        assert plain["cash_out_cost"] is None


def test_an_import_that_leaves_out_the_contracts_keeps_them_and_there_is_no_edit_form(
    tmp_path, monkeypatch
):
    """Changing one field of a credit line keeps its deals (hands-on review QA-R-01).

    Lines are no longer edited in the product (owner decision, 4 Dec 2026), so there is no
    edit form to read. The ETRM file that leaves the contract column out keeps the stored contracts;
    unlinking takes the column, sent blank, said out loud in the file.
    """

    from eurogas_nexus.db.models import CreditLineRecord

    engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    _import(engine, "etrm.credit_lines.v1", LINE_FILE)
    for name in ("analyst", "risk"):
        form = client.get("/api/portfolio/credit-lines/CNA", headers=_h(who, name))
        assert form.status_code in (404, 405), (name, form.status_code)

    raised = _import(
        engine,
        "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency\nCNA,Centrica plc,1500000,GBP\n",
    )
    assert raised.updated == 1
    with Session(engine) as session:
        line = session.get(CreditLineRecord, "CNA")
        assert line.limit_amount == 1_500_000
        assert line.contract_ids == ["nbp-supply"] and line.aliases == ["CENTRICA"]
        assert line.legal_entity == "EGN-UK" and line.receivable_days == 35
    # The supply contract is still measured against the line, with the ETRM sale.
    (row,) = client.get("/api/portfolio/credit-exposure", headers=_h(who, "analyst")).json()[
        "data"
    ]["rows"]
    assert row["legs"] == 2

    unlinked = _import(
        engine,
        "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency,contract_ids\n"
        "CNA,Centrica plc,1500000,GBP,\n",
    )
    assert unlinked.updated == 1
    (row,) = client.get("/api/portfolio/credit-exposure", headers=_h(who, "analyst")).json()[
        "data"
    ]["rows"]
    assert row["legs"] == 1
    with Session(engine) as session:
        assert not session.get(CreditLineRecord, "CNA").contract_ids
        audit = (
            session.query(AuditEventRecord)
            .filter_by(action="risk.credit_line.import", outcome="updated")
            .order_by(AuditEventRecord.event_ts_utc, AuditEventRecord.event_id)
            .all()
        )
    assert [event.after_summary for event in audit] == [
        {"limit_amount": 1_500_000},
        {"contract_ids": None},
    ]


def test_planning_starts_from_the_contracts_in_execution_and_the_calendar(tmp_path, monkeypatch):
    """Book -> Planning (AGENTS rule 19): the book's contracts with DCQ/ACQ and their window,
    the TSO calendar (here the network-code default, said as an assumption) and storage."""

    _engine, who = _setup(tmp_path, monkeypatch)
    client = TestClient(create_app())
    read = client.get("/api/optimization/planning-inputs", headers=_h(who, "analyst"))
    assert read.status_code == 200, read.text
    data = read.json()["data"]
    nbp = next(item for item in data["contracts"] if item["contract_id"] == "nbp-supply")
    assert nbp["name"] == "NBP supply" and nbp["hub"] == "NBP" and nbp["dcq_mwh"] == 1000.0
    assert nbp["acq_mwh"] >= 1000.0 * 365
    assert nbp["delivery_start"] <= data["gas_day"] <= nbp["delivery_end"]
    assert data["windows"]["basis"] == "assumption"
    assert data["windows"]["windows"][0]["window_id"] == "default-renomination"
    assert data["storage"] == []
