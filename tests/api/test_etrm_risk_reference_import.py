"""Credit lines and trader mandates come from the ETRM, by import only (owner decision, 4 Dec 2026).

Risk keeps both in the ETRM. The ``etrm.credit_lines.v1`` and ``etrm.trader_mandates.v1``
imports are the only way either changes here: the in-app edit routes are gone, each changed
row is audited with its fields before and after, and the limits pages say when the last
import changed one.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.api.app import create_app
from eurogas_nexus.application.import_contracts import run_import
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AuditEventRecord,
    CreditLineRecord,
    TraderMandateRecord,
    TradingBookRecord,
)
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)

NOW = datetime(2026, 12, 4, 6, 0, tzinfo=UTC)

LINES = (
    "counterparty_id,name,limit_amount,currency,aliases,collateral_amount,guarantee_amount,"
    "guarantee_expiry,contract_ids,receivable_days\n"
) + """TARN,Tarnwick Supply,2000000,GBP,TARNWICK;TARNWICK SUPPLY,0,500000,2026-12-31,tarn-sale,50
CORV,Corvane Energy,3000000,EUR,,,,,,
"""

MANDATES = (
    "mandate_id,trader,display_name,book_ids,hubs,max_net_mwh_per_month,max_tenor_months,"
    "min_hedge_ratio_pct,max_hedge_ratio_pct,instruments\n"
) + """M-A,atrader,A. Trader,GAS-1,NBP;ttf,300000,13,70,100,forward;future
"""


@pytest.fixture
def engine(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'risk-import.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            TradingBookRecord(
                book_id="GAS-1", name="Gas 1", legal_entity="LE1", region="NWE",
                business="Gas", base_currency="EUR", commodities=["gas"], active=True,
                updated_by="test", updated_at_utc=NOW,
            )
        )
        session.commit()
    return engine


def _import(engine, contract_id: str, text: str, *, commit: bool = True):
    with Session(engine) as session:
        report = run_import(
            contract_id, text, system="ETRM", session=session, commit=commit, now=NOW
        )
        if commit:
            session.commit()
    return report


def test_credit_lines_arrive_by_import_and_each_change_is_audited(engine):
    dry = _import(engine, "etrm.credit_lines.v1", LINES, commit=False)
    assert (dry.created, dry.updated, dry.committed) == (2, 0, False)
    with Session(engine) as session:
        assert session.query(CreditLineRecord).count() == 0

    report = _import(engine, "etrm.credit_lines.v1", LINES)
    assert (report.created, report.updated, report.unchanged) == (2, 0, 0)
    with Session(engine) as session:
        tarn = session.get(CreditLineRecord, "TARN")
        assert tarn.aliases == ["TARNWICK", "TARNWICK SUPPLY"]
        assert tarn.guarantee_amount == Decimal("500000")
        assert tarn.guarantee_expiry == date(2026, 12, 31)
        assert tarn.updated_by == "import:ETRM"
        corv = session.get(CreditLineRecord, "CORV")
        # A blank cell sets the field's default on a new line.
        assert (corv.collateral_amount, corv.receivable_days) == (0.0, 50)
        actions = [e.action for e in session.query(AuditEventRecord).all()]
    assert actions.count("risk.credit_line.import") == 2

    again = _import(engine, "etrm.credit_lines.v1", LINES)
    assert (again.created, again.updated, again.unchanged) == (0, 0, 2)

    # Risk raises Tarnwick's line in the ETRM; the file leaves the other columns out, so
    # they keep what is stored.
    raised = _import(
        engine, "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency\nTARN,Tarnwick Supply,2500000,GBP\n",
    )
    assert raised.updated == 1
    with Session(engine) as session:
        tarn = session.get(CreditLineRecord, "TARN")
        assert tarn.limit_amount == 2_500_000 and tarn.contract_ids == ["tarn-sale"]
        audit = (
            session.query(AuditEventRecord)
            .filter(AuditEventRecord.resource == "credit_line:TARN")
            .filter(AuditEventRecord.outcome == "updated")
            .one()
        )
        assert audit.before_summary == {"limit_amount": 2_000_000}
        assert audit.after_summary == {"limit_amount": 2_500_000}

    closed = _import(
        engine, "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency,status\nCORV,Corvane Energy,0,EUR,CLOSED\n",
    )
    assert closed.removed == 1
    with Session(engine) as session:
        assert session.get(CreditLineRecord, "CORV") is None


def test_a_bad_row_is_refused_with_its_reason(engine):
    report = _import(
        engine, "etrm.credit_lines.v1",
        "counterparty_id,name,limit_amount,currency\nX,X Gas,-5,EUR\nY,,1,EUR\n",
    )
    assert report.file_refused and not report.committed
    assert [r.reason_code for r in report.refused] == ["number_invalid", "value_required"]

    mandates = _import(
        engine, "etrm.trader_mandates.v1",
        "mandate_id,trader,display_name,book_ids,min_hedge_ratio_pct,max_hedge_ratio_pct,"
        "instruments\nM-1,a,A,NOPE,,,\nM-2,b,B,,90,70,\nM-3,c,C,,,,options\n",
    )
    assert [r.reason_code for r in mandates.refused] == [
        "book_unknown", "hedge_band_inverted", "instrument_unknown",
    ]


def test_mandates_arrive_by_import(engine):
    report = _import(engine, "etrm.trader_mandates.v1", MANDATES)
    assert report.created == 1
    with Session(engine) as session:
        mandate = session.get(TraderMandateRecord, "M-A")
        assert mandate.hubs == ["NBP", "TTF"]
        assert mandate.book_ids == ["GAS-1"]
        assert mandate.instruments == ["forward", "future"]
        assert (mandate.min_hedge_ratio_pct, mandate.max_hedge_ratio_pct) == (70, 100)
        assert mandate.physical_allowed and mandate.financial_allowed
        actions = {e.action for e in session.query(AuditEventRecord).all()}
    assert {"risk.mandate.import", "import.etrm.trader_mandates.v1"} <= actions


def test_nobody_edits_a_line_or_a_mandate_in_the_product(engine):
    with Session(engine) as session:
        risk = create_identity_principal(
            session, name="risk-import", display_name="Risk", role="REVIEWER", data_scopes=["*"],
        )
        _, bearer = create_identity_api_key(session, risk.principal_id, scopes=["*"])
        session.commit()
    _import(engine, "etrm.credit_lines.v1", LINES)
    client = TestClient(create_app())
    headers = {"X-Eurogas-Identity": bearer, "X-Eurogas-Api-Key": "test-public-api-token"}
    line = {"name": "Tarnwick Supply", "limit_amount": 1, "currency": "GBP"}
    for method, path, body in (
        ("PUT", "/api/portfolio/credit-lines/TARN", line),
        ("GET", "/api/portfolio/credit-lines/TARN", None),
        ("PUT", "/api/portfolio/trader-mandates/M-A",
         {"trader": "atrader", "display_name": "A. Trader"}),
    ):
        answer = client.request(method, path, json=body, headers=headers)
        assert answer.status_code in (404, 405), (method, path, answer.status_code)

    exposure = client.get("/api/portfolio/credit-exposure", headers=headers)
    assert exposure.status_code == 200, exposure.text
    assert exposure.json()["data"]["last_import_at_utc"].startswith("2026-12-04T06:00")
