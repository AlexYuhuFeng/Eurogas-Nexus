"""The demo desk at its declared scale (``seed_demo_desk.DESK_SCALE``, the one place it is said).

Finding 3 (acceptance 2026-12-03): the tester read 52 GWh/d of hub position today, 19.4 TWh
open on the ladder and an NBP day P&L of 24 million pounds: a utility's book, not two traders'.
The two gas traders' books stay at a tenth of that: hub contracts from tens of thousands of
therms a day to a few GWh/d, an open position of at most a few TWh, credit lines and mandates
sized to it, and the designed stories kept (the Rhinmark breach, Nordvik on watch, the hedge
gap on Haldor's front month).

The LNG desk beside them handles full-size cargoes (owner, 2026-12-14: "Yeah, you can scale it
up"): standard carriers of 0.94 to 1.13 TWh about every ten days with a small-scale cargo in
the mix, slots a terminal can send out together, and a mandate with room for a month's
programme and one more cargo, so a standard cargo added at Rotterdam is placed by hub sales,
not left to cash-out (it was left long: 407 GWh of a 140,000 m3 cargo on the rolled demo of
2026-12-14).
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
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
from eurogas_nexus.domain.market.units import DESK_ASSUMED_LNG_MWH_PER_M3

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
            session,
            name="desk-trader",
            display_name="Trader",
            role="ANALYST",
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


def _seed_module():
    spec = importlib.util.spec_from_file_location("seed_demo_desk_scale", SEED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCALE = _seed_module().DESK_SCALE


def test_the_demo_desk_is_two_traders_book(desk):
    client, sizing, contracts = desk
    low, high = SCALE.contract_mwh_d
    assert (low, high) == (10_000 / THERMS_PER_MWH, 5_000.0)
    # Each hub contract: tens of thousands of therms a day up to a few GWh/d.
    for cid, (_point, mwh_d) in contracts.items():
        assert low <= mwh_d <= high, (cid, mwh_d)

    today = _ok(client.get("/api/desk/today"))
    held = today["rows"][0]["position"]["today"]["value"]
    assert 0 < abs(held) <= SCALE.hub_position_mwh_d  # MWh/d across both books

    ladder = _ok(client.get("/api/portfolio/position-ladder"))
    totals = ladder["totals"]
    # At most a few TWh open across the whole book, counted gross (no net across hubs and
    # months: audit EN-06), the bound the cross-row net was held to before.
    gross_net = sum(abs(row["net_mwh"]) for row in ladder["rows"])
    assert SCALE.gas_books_open_mwh == 3_000_000
    assert totals["gross_tenor_mwh"] <= SCALE.gas_books_open_mwh
    assert gross_net <= SCALE.gas_books_open_mwh
    assert abs(totals["physical_mwh"]) <= SCALE.gas_books_open_mwh

    # The designed credit stories survive the rescale.
    utilisation = {cpty: row["net"] / row["limit"] for cpty, row in sizing.items()}
    assert utilisation["ALD"] < 0.75
    assert 0.75 <= utilisation["NVK"] <= 1.0
    assert utilisation["RHM"] > 1.0
    assert all(row["limit"] <= SCALE.credit_limit for row in sizing.values())


# ---------------------------------------------------------------------------- the LNG desk


def _programme(year_from: date):
    book = _seed_module()._load_demo_book()
    cargoes = book.programme(year_from, back_days=0, ahead_days=365)
    return book, cargoes


def test_the_lng_programme_is_full_size_cargoes_with_a_small_scale_one_in_the_mix():
    book, cargoes = _programme(date(2027, 1, 1))
    mwh_per_m3 = float(DESK_ASSUMED_LNG_MWH_PER_M3)
    assert SCALE.lng_mwh_per_m3 == mwh_per_m3 == 6.5  # the product's factor, not another

    standard = [c for c in cargoes if c.size_class == "standard"]
    small = [c for c in cargoes if c.size_class == "small-scale"]
    assert len(standard) + len(small) == len(cargoes) >= 36  # about three a month
    for cargo in standard:
        low, high = SCALE.standard_cargo_m3
        assert low <= cargo.volume_m3 <= high, cargo.number
        # 0.94 to 1.13 TWh: the volume at the product's factor.
        assert cargo.energy_gwh == pytest.approx(cargo.volume_m3 * mwh_per_m3 / 1_000, abs=0.05)
        assert 940 <= cargo.energy_gwh <= 1_131
        assert cargo.send_out_gwh_d == SCALE.send_out_gwh_d
    for cargo in small:
        low, high = SCALE.small_scale_cargo_m3
        assert low <= cargo.volume_m3 <= high and cargo.energy_gwh < 70, cargo.number
    # One or two small-scale cargoes in the book's window (completed, in progress, upcoming).
    window = book.COMPLETED_DAYS + book.KNOWN_DAYS
    for start in range(0, 365 - window, 7):
        first = date(2027, 1, 1) + timedelta(days=start)
        held = [c for c in small if first <= c.eta_day < first + timedelta(days=window)]
        assert 1 <= len(held) <= 3, first


def test_the_lng_slots_fit_their_terminals_and_one_is_always_sending_out():
    _book, cargoes = _programme(date(2027, 1, 1))
    capacity = dict(SCALE.terminal_send_out_gwh_d)
    by_day: dict[tuple[str, date], float] = {}
    for cargo in cargoes:
        # The slot sends the whole cargo out at its rate.
        assert cargo.send_out_days * cargo.send_out_gwh_d >= cargo.energy_gwh
        for k in range(cargo.send_out_days):
            key = (cargo.terminal, cargo.eta_day + timedelta(days=k))
            by_day[key] = by_day.get(key, 0.0) + cargo.send_out_gwh_d
    for (terminal, day), gwh in by_day.items():
        assert gwh <= capacity[terminal], (terminal, day, gwh)
    days = {day for _terminal, day in by_day}
    first, last = min(days), max(days)
    assert all(first + timedelta(days=k) in days for k in range((last - first).days + 1)), (
        "a gas day with no cargo sending out"
    )


def test_the_lng_mandate_has_room_for_a_months_programme_and_one_more_cargo():
    _book, cargoes = _programme(date(2027, 1, 1))
    by_month: dict[str, float] = {}
    for cargo in cargoes:
        for k in range(cargo.send_out_days):
            month = f"{cargo.eta_day + timedelta(days=k):%Y-%m}"
            sent = min(cargo.send_out_gwh_d, cargo.energy_gwh - k * cargo.send_out_gwh_d)
            by_month[month] = by_month.get(month, 0.0) + sent * 1_000
    largest = SCALE.standard_cargo_m3[1] * SCALE.lng_mwh_per_m3
    busiest = max(by_month.values())
    assert SCALE.lng_mandate_mwh_per_month >= busiest + largest
    assert SCALE.lng_mandate_mwh_per_month == 4 * largest
