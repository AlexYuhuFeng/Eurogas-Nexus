"""Finding 3 (acceptance 2026-12-03): the demo is a two-person desk, at a believable scale.

The tester read 52 GWh/d of hub position today, 19.4 TWh open on the ladder and an NBP day
P&L of 24 million pounds: a utility's book, not two traders'. The seed is now a tenth of that:
hub contracts from tens of thousands of therms a day to a few GWh/d, an open position of at
most a few TWh, credit lines and mandates sized to it, and the designed stories kept (the
Rhinmark breach, Nordvik on watch, the hedge gap on Haldor's front month).
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.api.app import create_app
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import UpstreamResourceContractRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)

SEED = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"
THERMS_PER_MWH = 34.1214


@pytest.fixture
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SEED)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    with Session(engine) as session:
        sizing = seed.seed(session, datetime.now(UTC), history_days=40)
        owner = create_identity_principal(
            session, name="desk-trader", display_name="Trader", role="ANALYST",
            data_scopes=["*"],
        )
        _, bearer = create_identity_api_key(
            session, owner.principal_id, display_name="desk", scopes=["*"]
        )
        session.commit()
        contracts = {
            row.contract_id: (row.delivery_point_name, row.delivery_quantity_mwh_per_day)
            for row in session.query(UpstreamResourceContractRecord)
            if row.book_id in ("demo-uk-nbp", "demo-nl-ttf")
            and row.delivery_quantity_mwh_per_day
            and row.contract_kind not in ("LNG_CARGO", "LNG_MSPA")  # a cargo is a cargo
        }
    client = TestClient(
        create_app(),
        headers={"X-Eurogas-Identity": bearer, "X-Eurogas-Api-Key": "test-public-api-token"},
    )
    return client, sizing, contracts


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_the_demo_desk_is_two_traders_book(desk):
    client, sizing, contracts = desk
    # Each hub contract: tens of thousands of therms a day up to a few GWh/d.
    for cid, (_point, mwh_d) in contracts.items():
        assert 10_000 / THERMS_PER_MWH <= mwh_d <= 5_000, (cid, mwh_d)

    today = _ok(client.get("/api/desk/today"))
    held = today["rows"][0]["position"]["today"]["value"]
    assert 0 < abs(held) <= 6_000  # MWh/d across both books: a few GWh/d

    ladder = _ok(client.get("/api/portfolio/position-ladder"))
    totals = ladder["totals"]
    # At most a few TWh open across the whole book, counted gross (no net across hubs and
    # months: audit EN-06), the bound the cross-row net was held to before.
    gross_net = sum(abs(row["net_mwh"]) for row in ladder["rows"])
    assert totals["gross_tenor_mwh"] <= 3_000_000
    assert gross_net <= 3_000_000
    assert abs(totals["physical_mwh"]) <= 3_000_000

    # The designed credit stories survive the rescale.
    utilisation = {cpty: row["net"] / row["limit"] for cpty, row in sizing.items()}
    assert utilisation["ALD"] < 0.75
    assert 0.75 <= utilisation["NVK"] <= 1.0
    assert utilisation["RHM"] > 1.0
    assert all(row["limit"] <= 5_000_000 for row in sizing.values())
