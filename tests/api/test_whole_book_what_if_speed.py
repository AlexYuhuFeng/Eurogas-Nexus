"""A cold what-if on the seeded desk is bounded, and what it reuses never changes an answer.

Measured on the demo on 15 Dec 2026: a trader's what-if (a 910 GWh cargo added at TTF, priced
TTF January less 0.10) took 4.8 to 10.3 s on the API, ``read_ms`` 4186 of it: the compose read
every price observation of a 400-day look-back (35k rows on the full-size demo store) and
repeated reads per cargo and per price. The compose now reads the observations of the delivery
months it prices (``price_resolver.open_monthly_price_book``), reads what every cargo's plan
reads once (``db/read_once``), and the what-if keeps the plans of the books planned lately
(``whole_book_what_if._planned``, keyed by the book itself).

Pinned here: the statements a cold what-if issues over the wire (a per-row read or a second
pass over a table shows as a higher count), and that an answer given from kept plans and
reads is, to the cent and in every field but its timing, the answer computed from scratch:
after the book changes (a schedule line, a price), and for callers of different book scope.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application import price_resolver
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import GasDayScheduleLineRecord, MarketQuoteRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)

PUBLIC_TOKEN = "test-public-api-token"
DEMO = Path(__file__).resolve().parents[2] / "scripts" / "demo"
PATH = "/api/desk/whole-book/what-if"
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
#: The owner's question: a cargo added at TTF, priced TTF January less 0.10.
CARGO = {
    "kind": "add_cargo",
    "at": "TTF",
    "energy_mwh": 30000,
    "send_out_mwh_per_day": 10000,
    "price_terms": {
        "basis": "index",
        "unit": "EUR/MWh",
        "index": {"index": "TTF", "product": "pricing_month", "averaging": "pricing_month"},
        "premium": -0.1,
        "pricing_month": "2027-01",
    },
}
HALDOR = {"kind": "cancel", "target": "in:contract:demo-haldor-24"}
#: Statements of one cold what-if over the wire on the seeded desk (every engine, every
#: session: the route's, the position ladder's and the price reads' own). Measured 15 Dec 2026:
#: 87, from 175 before the what-if speed pass (one quote read per price, 88 of them; nine reads
#: per cargo; a slot read per gas day).
COLD_STATEMENTS = 100


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_what_if_speed", DEMO / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'what_if_speed.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    monkeypatch.setattr(asking, "_clock", lambda: NOW)
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    who = {}
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=2)
        session.commit()
        for name, seen in (
            ("trader", ["*"]),
            # Every book of the desk by region: another book scope that sees the whole book.
            ("region", ["BOOKS:REGION:europe"]),
            ("one_book", ["BOOKS:BOOK:demo-nl-ttf"]),
        ):
            row = create_identity_principal(
                session, name=f"speed.{name}", display_name=name, role="SCHEDULER",
                data_scopes=seen,
            )
            _key, bearer = create_identity_api_key(
                session, row.principal_id, display_name="t", scopes=["*"]
            )
            who[name] = {"X-Eurogas-Api-Key": PUBLIC_TOKEN, "X-Eurogas-Identity": bearer}
        session.commit()
    _forget()
    yield TestClient(create_app()), who, engine
    _forget()


def _forget() -> None:
    """Nothing kept from an earlier question: the next one is computed from scratch."""

    with asking._PLANNED_GUARD:
        asking._PLANNED.clear()
    price_resolver.clear_price_book_cache()


def _ask(client, headers, *changes) -> dict:
    body = client.post(PATH, json={"changes": list(changes)}, headers=headers)
    assert body.status_code == 200, body.text
    return body.json()["data"]


def _answer(data: dict) -> dict:
    """Every field of the answer but its timing."""

    found = dict(data["what_if"])
    found.pop("timing")
    return {"what_if": found, "choices": data["choices"], "empty": data["empty"]}


def _fresh(client, headers, *changes) -> dict:
    _forget()
    return _answer(_ask(client, headers, *changes))


def test_a_cold_what_if_reads_a_bounded_number_of_statements(desk, monkeypatch) -> None:
    client, who, _engine = desk
    read: list[dict] = []
    candidates = price_resolver.observation_candidates

    def observation_candidates(session, **kwargs):
        read.append(kwargs)
        return candidates(session, **kwargs)

    _ask(client, who["trader"], HALDOR)  # the app's own first-request work, not the question's
    _forget()
    monkeypatch.setattr(price_resolver, "observation_candidates", observation_candidates)
    seen: list[str] = []

    def count(_conn, _cursor, statement, *_args) -> None:
        seen.append(statement)

    event.listen(Engine, "before_cursor_execute", count)
    try:
        data = _ask(client, who["trader"], CARGO)
    finally:
        event.remove(Engine, "before_cursor_execute", count)
    assert data["what_if"]["asked"]["changes"][0]["priced"] is True
    statements = [text for text in seen if text.lstrip().upper().startswith("SELECT")]
    assert len(statements) <= COLD_STATEMENTS, (
        f"a cold what-if issued {len(statements)} statements (pinned bound {COLD_STATEMENTS})"
    )
    # The price observations are read by the delivery months asked, never the look-back whole.
    assert read and all(
        kwargs.get("period_range") or kwargs.get("period_starts") for kwargs in read
    ), "the what-if read the price observations of the whole look-back"
    # One read of the ticks' depth, not one per price.
    assert sum("FROM market_quotes" in text for text in statements) <= 4


def test_an_answer_from_kept_plans_is_the_answer_from_scratch(desk) -> None:
    client, who, engine = desk
    trader = who["trader"]
    _ask(client, trader, HALDOR)  # the book without the change is planned and kept
    kept = _answer(_ask(client, trader, CARGO))
    assert kept == _fresh(client, trader, CARGO)
    assert kept["what_if"]["impact"]["amount"] != 0

    # A schedule line changes (the customer takes more today): another book, another plan.
    with Session(engine) as session:
        line = session.get(GasDayScheduleLineRecord, "demo-gd-20261117-uk-offtake")
        line.quantity_mwh = 2000.0
        session.commit()
    changed = _answer(_ask(client, trader, CARGO))
    assert changed == _fresh(client, trader, CARGO)
    assert changed["what_if"]["before"] != kept["what_if"]["before"]

    # A price changes: every TTF quote 5 EUR/MWh higher.
    _ask(client, trader, CARGO)
    with Session(engine) as session:
        for quote in session.query(MarketQuoteRecord).filter(MarketQuoteRecord.hub == "TTF"):
            quote.bid_price = None if quote.bid_price is None else quote.bid_price + 5.0
            quote.ask_price = None if quote.ask_price is None else quote.ask_price + 5.0
            quote.observed_at_utc = NOW - timedelta(minutes=1)
        session.commit()
    repriced = _answer(_ask(client, trader, CARGO))
    assert repriced == _fresh(client, trader, CARGO)
    assert repriced["what_if"]["before"]["value"] != changed["what_if"]["before"]["value"]


def test_callers_of_another_book_scope_get_their_own_answer(desk) -> None:
    client, who, _engine = desk
    trader = _answer(_ask(client, who["trader"], CARGO))
    # A caller who sees every book through another scope: the plans kept for the trader's
    # book answer the same book, so the answer is the one computed from scratch for them.
    region = _answer(_ask(client, who["region"], CARGO))
    assert region == _fresh(client, who["region"], CARGO)
    assert region["what_if"] == trader["what_if"]
    # A caller who does not see every book is told so, whatever was planned for another.
    _ask(client, who["trader"], CARGO)
    one = client.post(PATH, json={"changes": [CARGO]}, headers=who["one_book"])
    assert one.status_code == 200, one.text
    data = one.json()["data"]
    assert data["what_if"] is None and data["empty"] == {"code": "not_in_scope"}
