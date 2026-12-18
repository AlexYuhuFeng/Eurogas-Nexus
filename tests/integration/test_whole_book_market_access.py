"""The whole-book plan acts only where the organisation has access (WB-12).

The ETRM keeps the list of where the organisation is registered to act; core holds a read
copy through the ``etrm.market_access.v1`` import. Hub trades, new capacity and what a
terminal offers are planned only where an access is in force on the gas day. A kind with no
row at all is not limited, and what the firm already holds is never asked.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import import_contracts as contracts
from eurogas_nexus.application import market_event_capture as capture
from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application.import_contracts import ImportContractError
from eurogas_nexus.application.market_access import (
    Access,
    AccessList,
    access_document,
    read_access,
)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import ErpReferenceRecord, OptimizationRunRecord
from eurogas_quant.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
HEADER = "access_id,kind,party,status,valid_from,valid_to,party_name,reference"
ZEE = "Zeebrugge terminal"
#: The three operators the shipped network names on the crossing between TTF and NBP.
OPERATORS = (
    "ACC-TSO-0001,tso,GTS,active,,,,shipper EX-0417",
    "ACC-TSO-0002,tso,BBL,active,,,BBL company,",
    "ACC-TSO-0003,tso,National Gas,active,,,National Gas TSO,",
)


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_market_access", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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


def _send(session, *rows: str, when: datetime = NOW, on_error: str = "reject_file"):
    """Import the list as the operator's script does, and keep it."""

    report = contracts.run_import(
        "etrm.market_access.v1",
        "\n".join((HEADER, *rows)) + "\n",
        system="etrm",
        session=session,
        commit=True,
        now=when,
        on_error=on_error,
    )
    session.commit()
    return report


def _markets(composed) -> dict[str, list[date]]:
    found: dict[str, list[date]] = {}
    for market in composed.book.markets:
        found.setdefault(market.node, []).append(market.day)
    return found


def _new_capacity(composed) -> dict[str, list[date]]:
    found: dict[str, list[date]] = {}
    for link in composed.book.links:
        if link.level == "capacity" and link.link_id.startswith("capacity:"):
            found.setdefault(link.link_id, []).append(link.day)
    return found


def _runs(session) -> list[OptimizationRunRecord]:
    return (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.optimization_type == whole_book.OPTIMIZATION_TYPE)
        .order_by(OptimizationRunRecord.created_at_utc)
        .all()
    )


def _deliver(session, now=NOW, kinds=capture.KINDS) -> dict:
    capture.capture(session, now_utc=now, kinds=kinds)
    session.commit()
    summary = outbox.process(session, whole_book.CONSUMER_NAME, now_utc=now, limit=5000)
    session.commit()
    return summary


# ------------------------------------------------------------------------- the read copy


def test_the_list_is_imported_as_the_etrm_exports_it_and_read_back(engine) -> None:
    with Session(engine) as session:
        first = _send(
            session,
            "ACC-HUB-0001,hub,ttf,active,,,,",
            "acc-tso-0001,tso,GTS,active,2025-10-01,,Gasunie Transport Services,shipper EX-0417",
            "ACC-TER-0001,terminal,Zeebrugge LNG,pending,,,,",
            "ACC-CPY-0001,counterparty,Example Energy,ended,2024-01-01,2026-06-30,,",
        )
        assert (first.created, first.updated, first.unchanged, first.refused) == (4, 0, 0, [])
        again = _send(
            session,
            "ACC-HUB-0001,hub,TTF,active,,,,",
            "ACC-TER-0001,terminal,Zeebrugge LNG,active,2026-11-20,,,",
        )
        assert (again.created, again.updated, again.unchanged) == (0, 1, 1)

        held = read_access(session)
        rows = {row.access_id: row for row in held.rows}
        assert set(rows) == {"ACC-HUB-0001", "ACC-TSO-0001", "ACC-TER-0001", "ACC-CPY-0001"}
        assert rows["ACC-HUB-0001"].party == "TTF" and rows["ACC-HUB-0001"].system == "ETRM"
        tso = rows["ACC-TSO-0001"]
        assert (tso.party, tso.party_name, tso.reference, tso.valid_from) == (
            "GTS",
            "Gasunie Transport Services",
            "shipper EX-0417",
            date(2025, 10, 1),
        )
        # A key stays in the list for good: an access that is over is sent as ended.
        assert rows["ACC-CPY-0001"].state(TODAY) == "ended"
        assert rows["ACC-TER-0001"].state(TODAY) == "not_started"
        assert rows["ACC-TER-0001"].state(date(2026, 11, 20)) == "in_force"
        # The rows sit beside the ERP's references and are not read as one of them.
        kinds = {row.kind for row in session.query(ErpReferenceRecord)}
        assert "access" in kinds

        document = access_document(session, TODAY)
        assert [row["access_id"] for row in document["rows"]] == [
            "ACC-TSO-0001",
            "ACC-TER-0001",
            "ACC-HUB-0001",
            "ACC-CPY-0001",
        ]
        assert document["planned"] == ["hub", "tso", "terminal"]
        assert document["not_recorded"] == []
        assert document["rows"][1]["state"] == "not_started"
        assert document["systems"] == ["ETRM"] and document["gas_day"] == "2026-11-17"


def test_a_row_that_does_not_fit_is_refused_with_its_line_and_nothing_is_kept(engine) -> None:
    with Session(engine) as session:
        report = _send(
            session,
            "ACC-HUB-0001,hub,TTF,active,,,,",
            "A!,hub,TTF,active,,,,",
            "ACC-X-0002,pipeline,GTS,active,,,,",
            "ACC-X-0003,tso,,active,,,,",
            "ACC-X-0004,hub,Title Transfer Facility,active,,,,",
            "ACC-X-0005,tso,GTS,live,,,,",
            "ACC-X-0006,tso,GTS,active,2026-12-01,2026-11-01,,",
            "ACC-X-0007,tso,GTS,active,01/12/2026,,,",
            "ACC-HUB-0001,hub,NBP,active,,,,",
        )
        assert [(item.line, item.reason_code) for item in report.refused] == [
            (3, "key_invalid"),
            (4, "kind_invalid"),
            (5, "value_required"),
            (6, "party_invalid"),
            (7, "status_invalid"),
            (8, "dates_reversed"),
            (9, "date_invalid"),
            (10, "duplicate_key"),
        ]
        assert report.file_refused and read_access(session).rows == ()

        # A column that could carry a sign-in secret refuses the whole file.
        with pytest.raises(ImportContractError) as refused:
            contracts.run_import(
                "etrm.market_access.v1",
                "access_id,kind,party,status,portal_password\nACC-1,hub,TTF,active,x\n",
                system="etrm",
                session=session,
                commit=True,
                now=NOW,
            )
        assert refused.value.code == "column_forbidden"
        assert read_access(session).rows == ()


def test_an_access_is_in_force_by_status_and_dates_under_either_name() -> None:
    held = AccessList(
        [
            Access("A-1", "ETRM", "tso", "National Gas", "active", party_name="National Gas TSO"),
            Access("A-2", "ETRM", "tso", "GTS", "suspended"),
            Access("A-3", "ETRM", "tso", "Fluxys", "active", valid_to=date(2026, 11, 18)),
            Access("A-4", "ETRM", "hub", "TTF", "active", valid_from=date(2026, 11, 19)),
        ]
    )
    assert held.recorded("tso") and held.recorded("hub") and not held.recorded("terminal")
    assert held.not_recorded() == ["terminal"]
    # A kind with no row at all is not limited.
    assert held.open("terminal", "Anywhere LNG", TODAY)
    # The name the list uses or the name the platform uses, in any case and spacing.
    assert held.open("tso", "national gas tso", TODAY) and held.open("tso", "National  Gas", TODAY)
    assert held.state("tso", "GTS", TODAY) == "suspended"
    assert held.state("tso", "Fluxys", date(2026, 11, 19)) == "expired"
    assert held.state("tso", "Nobody", TODAY) == "missing"
    # A point two operators share is open when either is registered.
    assert held.open("tso", ["Nobody / National Gas TSO", "Nobody", "National Gas TSO"], TODAY)
    assert held.state("hub", "TTF", TODAY) == "not_started"
    assert held.open("hub", "ttf", date(2026, 11, 19))
    assert AccessList.said("suspended") == "access suspended"


# ------------------------------------------------------------------------------- the plan


def test_with_no_list_the_plan_is_not_limited_and_says_so(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    assert composed.access == {"limited": [], "not_recorded": ["hub", "tso", "terminal"]}
    assert (
        "No access list is held for hubs, TSOs and LNG terminals: the plan is not limited "
        "there to where the organisation is registered."
    ) in composed.assumptions
    assert set(_markets(composed)) >= {"TTF", "NBP"}
    assert set(_new_capacity(composed)) == {"capacity:NBP>TTF", "capacity:TTF>NBP"}
    assert whole_book.given_document(composed)["access"] == composed.access


def test_hub_trades_are_planned_only_at_hubs_in_force_on_the_gas_day(engine) -> None:
    with Session(engine) as session:
        before = whole_book.compose(session, now=NOW)
        _send(
            session,
            "ACC-HUB-0001,hub,TTF,active,,,,",
            "ACC-HUB-0002,hub,NBP,active,2026-11-20,,,",
        )
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    markets = _markets(composed)
    assert markets["TTF"] == list(DAYS)
    assert markets["NBP"] == list(DAYS[3:])
    assert "CEGH" in _markets(before) and "CEGH" not in markets
    assert "NBP: access not in force yet on 17 Nov to 19 Nov; no trade planned" in composed.left_out
    assert "CEGH: not on the access list on 17 Nov to 30 Nov; no trade planned" in composed.left_out
    assert composed.access == {"limited": ["hub"], "not_recorded": ["tso", "terminal"]}
    assert (
        "No access list is held for TSOs and LNG terminals: the plan is not limited there to "
        "where the organisation is registered."
    ) in composed.assumptions
    # No step of any plan trades where the organisation may not.
    closed = {("NBP", day) for day in DAYS[:3]}
    for plan in result.plans:
        for action in plan.actions:
            if action.kind in ("buy", "sell"):
                assert action.where != "CEGH"
                assert (action.where, action.first_day) not in closed
    # What the book holds is planned as before: the list never takes a line out.
    assert [(i.inflow_id, i.day) for i in composed.book.inflows] == [
        (i.inflow_id, i.day) for i in before.book.inflows
    ]
    assert [(o.outflow_id, o.day) for o in composed.book.outflows] == [
        (o.outflow_id, o.day) for o in before.book.outflows
    ]


def test_new_capacity_needs_every_operator_of_the_crossing(engine) -> None:
    with Session(engine) as session:
        _send(session, *OPERATORS[:1], "ACC-TSO-0002,tso,BBL,suspended,,,BBL company,")
        partly = whole_book.compose(session, now=NOW)
        _send(session, *OPERATORS[:2], "ACC-TSO-0003,tso,National Gas,active,2026-11-24,,,")
        named_otherwise = whole_book.compose(session, now=NOW)
        _send(session, "ACC-TSO-0003,tso,National Gas,active,2026-11-24,,National Gas TSO,")
        later = whole_book.compose(session, now=NOW)
        result = optimise(later.book)

    # One operator of three suspended: no new capacity either way, and the plan says whose.
    assert _new_capacity(partly) == {}
    assert (
        "TTF to NBP: new capacity not offered on 17 Nov to 30 Nov (BBL company: access suspended)"
    ) in partly.left_out
    assert (
        "NBP to TTF: new capacity not offered on 17 Nov to 30 Nov (National Gas TSO: not on "
        "the access list)"
    ) in partly.left_out
    # Capacity the firm already holds is a position, not an access: it stays in the plan.
    held = [link for link in partly.book.links if link.level == "held"]
    assert {link.link_id for link in held} >= {"route:demo-route-ttf-nbp-bbl"}
    # The list names the operator its own way: the plan looks for the platform's name, and
    # says which name it did not find.
    assert _new_capacity(named_otherwise) == {}
    assert any(
        "National Gas TSO: not on the access list" in note for note in named_otherwise.left_out
    )
    # With the platform's name beside it, the access counts from its first gas day.
    assert _new_capacity(later) == {
        "capacity:NBP>TTF": list(DAYS[7:]),
        "capacity:TTF>NBP": list(DAYS[7:]),
    }
    assert (
        "TTF to NBP: new capacity not offered on 17 Nov to 23 Nov (National Gas TSO: access "
        "not in force yet)"
    ) in later.left_out
    assert later.access == {"limited": ["tso"], "not_recorded": ["hub", "terminal"]}
    for plan in result.plans:
        for action in plan.actions:
            if action.where.startswith("capacity:"):
                assert action.first_day >= DAYS[7]


def test_what_a_terminal_offers_is_taken_only_where_the_organisation_is_its_user(engine) -> None:
    with Session(engine) as session:
        _seed_module().seed_lng_disruption_case(session, NOW)
        session.commit()
        open_ = whole_book.compose(session, now=NOW)
        _send(session, "ACC-TER-0001,terminal,Gate terminal,active,,,,")
        elsewhere = whole_book.compose(session, now=NOW)
        _send(session, "ACC-TER-0002,terminal,Zeebrugge terminal,active,2026-11-26,,,")
        from_26 = whole_book.compose(session, now=NOW)

    (terminal,) = open_.terminals
    assert terminal["links"] == ["sendout:demo-d1-zee", "offer:demo-d1-send"]
    assert terminal["stores"] == ["tank:demo-d1-zee", "offer:demo-d1-store"]
    # Not a user of this terminal: the slot the firm holds is planned, the offers are not.
    (terminal,) = elsewhere.terminals
    assert terminal["links"] == ["sendout:demo-d1-zee"]
    assert terminal["stores"] == ["tank:demo-d1-zee"]
    assert not any(link.link_id.startswith("offer:") for link in elsewhere.book.links)
    assert any(
        note.startswith(f"{ZEE}: not on the access list on ")
        and note.endswith("what the terminal has on offer is not planned")
        for note in elsewhere.left_out
    )
    own = [link for link in elsewhere.book.links if link.link_id == "sendout:demo-d1-zee"]
    assert [link.day for link in own] == [
        link.day for link in open_.book.links if link.link_id == "sendout:demo-d1-zee"
    ]
    # A user from 26 Nov: the offers count on the gas days from then.
    extra = [link for link in from_26.book.links if link.link_id == "offer:demo-d1-send"]
    assert extra and min(link.day for link in extra) == date(2026, 11, 26)
    assert from_26.access["limited"] == ["terminal"]


def test_a_changed_list_runs_the_book_again_and_an_unchanged_one_does_not(engine) -> None:
    with Session(engine) as session:
        _deliver(session)
        assert len(_runs(session)) == 1

        _send(session, "ACC-HUB-0001,hub,TTF,active,,,,", "ACC-HUB-0002,hub,NBP,active,,,,")
        first = _deliver(session, now=NOW + timedelta(minutes=3), kinds=("book",))
        runs = _runs(session)
        assert first["claimed"] == 1 and len(runs) == 2
        assert runs[1].input_snapshot["trigger"] == "book.changed book:gas-days"
        assert runs[1].input_snapshot["access"] == {
            "limited": ["hub"],
            "not_recorded": ["tso", "terminal"],
        }

        # The same list sent again, and a change to a kind the plan does not draw on.
        _send(
            session,
            "ACC-HUB-0001,hub,TTF,active,,,,",
            "ACC-CPY-0001,counterparty,Example Energy,active,,,,",
            when=NOW + timedelta(minutes=5),
        )
        same = _deliver(session, now=NOW + timedelta(minutes=6), kinds=("book",))
        assert same["claimed"] == 0 and len(_runs(session)) == 2

        # An access suspended is a change of what the plan may do.
        _send(session, "ACC-HUB-0002,hub,NBP,suspended,,,,", when=NOW + timedelta(minutes=8))
        second = _deliver(session, now=NOW + timedelta(minutes=9), kinds=("book",))
        runs = _runs(session)
        assert second["claimed"] == 1 and len(runs) == 3
        assert any(
            note.startswith("NBP: access suspended on ")
            for note in runs[2].input_snapshot["left_out"]
        )
