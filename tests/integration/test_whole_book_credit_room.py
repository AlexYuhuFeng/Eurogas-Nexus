"""Who a hub sale of the plan could be dealt with bilaterally (WB-21).

A sell step names no buyer and a sale over an exchange uses no credit line, so a credit line
never caps the plan. Asked for one sale, the answer is the counterparties the organisation
has onboarded (the ETRM's access list) that hold a credit line, each with the room the Limits
page shows and the room left once the sale's worth is owed.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import import_contracts as contracts
from eurogas_nexus.application.caller import AuthenticatedPrincipal, Caller, firm_caller
from eurogas_nexus.application.limits_service import credit_exposure_rows
from eurogas_nexus.application.whole_book_credit import bilateral_room
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import CreditLineRecord

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
HEADER = "access_id,kind,party,status,valid_from,valid_to,party_name,reference"
ALD, NVK, RHM = "ALD", "NVK", "RHM"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_credit_room", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=5)
        session.commit()
    return engine


def _send(session, *rows: str) -> None:
    """Import the access list as the operator's script does, and keep it."""

    contracts.run_import(
        "etrm.market_access.v1",
        "\n".join((HEADER, *rows)) + "\n",
        system="etrm",
        session=session,
        commit=True,
        now=NOW,
    )
    session.commit()


def _line(engine, counterparty_id: str, **terms) -> None:
    with Session(engine) as session:
        record = session.get(CreditLineRecord, counterparty_id)
        for name, value in terms.items():
            setattr(record, name, value)
        session.commit()


def _room(amount: float = 15_000.0, currency: str = "EUR", caller: Caller | None = None):
    return bilateral_room(caller or firm_caller(), TODAY, amount=amount, currency=currency)


def _ids(found) -> list[str]:
    return [row["counterparty_id"] for row in found["counterparties"]]


def _measured() -> dict[str, dict]:
    return {row["counterparty_id"]: row for row in credit_exposure_rows(firm_caller(), TODAY).rows}


# ------------------------------------------------------------------------- the room


def test_the_room_is_the_limits_pages_own_and_the_sale_is_taken_off_it(engine) -> None:
    found = _room()
    measured = _measured()

    assert found["amount"] == 15_000.0 and found["currency"] == "EUR"
    assert found["as_of"] == TODAY.isoformat()
    assert sorted(_ids(found)) == [ALD, NVK, RHM]
    for row in found["counterparties"]:
        line = measured[row["counterparty_id"]]
        assert row["room"] == line["headroom"]
        assert row["limit"] == line["limit"] and row["currency"] == line["currency"]
        assert row["room_after"] == pytest.approx(row["room"] - row["sale"], abs=0.011)
        assert row["fits"] is (row["room_after"] >= 0)
    by_id = {row["counterparty_id"]: row for row in found["counterparties"]}
    # A line in the sale's currency is owed the sale's own worth; another, its worth there.
    assert by_id[RHM]["sale"] == 15_000.0
    assert 0 < by_id[ALD]["sale"] < 15_000.0 and by_id[ALD]["currency"] == "GBP"
    assert by_id[ALD]["sale"] == by_id[NVK]["sale"]


def test_a_sale_larger_than_the_room_does_not_fit_and_comes_last(engine) -> None:
    room = {row["counterparty_id"]: row for row in _room()["counterparties"]}[RHM]["room"]

    found = _room(amount=room + 10_000.0)
    last = found["counterparties"][-1]

    assert last["counterparty_id"] == RHM
    assert last["fits"] is False and last["room_after"] == pytest.approx(-10_000.0)
    assert [row["fits"] for row in found["counterparties"]] == [True, True, False]
    # Among the ones it fits, the most room left first.
    assert _ids(found)[:2] == [ALD, NVK]


def test_a_line_already_over_its_limit_has_no_room_and_is_still_named(engine) -> None:
    _line(engine, NVK, limit_amount=1_000.0)

    row = {row["counterparty_id"]: row for row in _room()["counterparties"]}[NVK]

    assert row["room"] < 0 and row["fits"] is False


def test_an_expired_line_is_left_out_and_counted(engine) -> None:
    _line(engine, ALD, valid_until=date(2026, 11, 16))

    found = _room()

    assert sorted(_ids(found)) == [NVK, RHM]
    assert found["left_out"] == {"not_onboarded": 0, "expired": 1}


def test_a_sale_that_cannot_be_put_in_a_lines_currency_is_not_judged(engine) -> None:
    _line(engine, RHM, currency="XTS")

    found = _room()
    row = {row["counterparty_id"]: row for row in found["counterparties"]}[RHM]

    # Unknown is not zero and not enough: the room stands, the sale is not taken off it.
    assert row["sale"] is None and row["room_after"] is None and row["fits"] is None
    assert [row["fits"] for row in found["counterparties"]] == [True, True, None]


# ------------------------------------------------------------- onboarded counterparties


def test_while_the_access_list_names_no_counterparty_every_line_is_given(engine) -> None:
    with Session(engine) as session:
        _send(session, "ACC-HUB-0001,hub,TTF,active,,,,")

    found = _room()

    assert found["access_listed"] is False
    assert sorted(_ids(found)) == [ALD, NVK, RHM]
    assert found["left_out"] == {"not_onboarded": 0, "expired": 0}


def test_only_counterparties_onboarded_and_in_force_are_given(engine) -> None:
    with Session(engine) as session:
        _send(
            session,
            "ACC-CPY-0001,counterparty,ALD,active,,,,",
            "ACC-CPY-0002,counterparty,NVK,suspended,,,,",
            "ACC-CPY-0003,counterparty,Some Other Trading,active,,,,",
        )

    found = _room()

    assert found["access_listed"] is True
    assert _ids(found) == [ALD]
    # Suspended, and not on the list at all.
    assert found["left_out"] == {"not_onboarded": 2, "expired": 0}


@pytest.mark.parametrize(
    "row",
    (
        "ACC-CPY-0001,counterparty,Rhinmark Handel GmbH,active,,,,",
        "ACC-CPY-0001,counterparty,X-77,active,,,rhinmark handel gmbh,",
        "ACC-CPY-0001,counterparty,RHINMARK HANDEL GMBH,active,2026-01-01,2026-12-31,,",
    ),
)
def test_a_counterparty_is_found_by_any_way_its_line_names_it(engine, row) -> None:
    with Session(engine) as session:
        _send(session, row)

    assert _ids(_room()) == [RHM]


@pytest.mark.parametrize(
    "row",
    (
        "ACC-CPY-0001,counterparty,RHM,active,2026-12-01,,,",
        "ACC-CPY-0001,counterparty,RHM,active,,2026-11-16,,",
        "ACC-CPY-0001,counterparty,RHM,pending,,,,",
        "ACC-CPY-0001,counterparty,RHM,ended,,,,",
    ),
)
def test_an_onboarding_not_in_force_today_gives_no_one(engine, row) -> None:
    with Session(engine) as session:
        _send(session, row)

    found = _room()

    assert found["counterparties"] == []
    assert found["left_out"]["not_onboarded"] == 3


# --------------------------------------------------------------------------- who may ask


def test_a_caller_who_may_not_read_limits_gets_nothing(engine) -> None:
    viewer = Caller(
        AuthenticatedPrincipal(
            principal_id="p-viewer",
            name="viewer",
            principal_type="USER",
            role="VIEWER",
            status="ACTIVE",
            data_scopes=("*",),
            roles=("VIEWER",),
        )
    )

    assert _room(caller=viewer) is None


def test_asking_changes_nothing(engine) -> None:
    with Session(engine) as session:
        before = [
            (row.counterparty_id, row.limit_amount, row.updated_at_utc)
            for row in session.query(CreditLineRecord).order_by(CreditLineRecord.counterparty_id)
        ]

    _room()
    _room(amount=5e6)

    with Session(engine) as session:
        after = [
            (row.counterparty_id, row.limit_amount, row.updated_at_utc)
            for row in session.query(CreditLineRecord).order_by(CreditLineRecord.counterparty_id)
        ]
    assert after == before
