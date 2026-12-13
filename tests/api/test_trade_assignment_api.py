"""The Trades page (D44, slice 3): a trade's trader and book assigned, the decision
behind it linked, the same trade twice shown until kept apart, and the trade feeds' status.

Traders, books, counterparties and opportunities are invented.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from eurogas_nexus.db.models import AuditEventRecord, CapturedDealRecord, OpportunityRecord
from tests.api.test_deal_capture_api import DAY, NOW, _import, desk  # noqa: F401
from tests.api.test_phone_trade_ticket_api import _record

ASSIGN = "/api/desk/deals/assign"


def _rows(client, headers):
    response = client.get("/api/desk/deals", params={"day": DAY.isoformat()}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _opportunity(opportunity_id: str, *, books: list[str]) -> OpportunityRecord:
    return OpportunityRecord(
        opportunity_id=opportunity_id, opp_key=f"key-{opportunity_id}", type="time_spread",
        lane="book", state="actionable", assessed_state="actionable", version=1,
        claim_key="spread.month", claim_fields={"hub": "TTF"},
        claim_text="TTF Dec over Jan for the storage book", headline_value=Decimal("0.4"),
        headline_unit="EUR/MWh", period_label="Dec-26", period_start=DAY,
        period_end=DAY + timedelta(days=30), quality_class="sourced", simulated=False,
        book_ids=books, source_families=[], reasons=[], first_seen_utc=NOW,
        last_evaluated_utc=NOW, last_changed_utc=NOW, consecutive_seen=2, consecutive_missed=0,
        surfaced=True, expires_at_utc=NOW + timedelta(hours=2), snapshot_id="snap",
        evaluation_id="oeval-1", evaluator="time_spread", evaluator_version="1",
    )  # fmt: skip


def test_a_screen_trade_is_assigned_a_trader_and_book_that_the_next_export_keeps(desk):  # noqa: F811
    engine, who, client = desk
    assert _import(client, who["head"], "ice_deal_report_day1.csv").status_code == 200
    data = _rows(client, who["head"])
    # No feed is connected in this release; the page says so instead of faking one.
    assert data["feeds"]["feeds"] == [] and data["feeds"]["last_file_at_utc"] is not None

    moved = client.post(ASSIGN, json={"deal_key": "ICE:9100001", "trader": "Mira Okafor",
                                      "book": "desk-b"}, headers=who["head"])
    assert moved.status_code == 200, moved.text
    body = moved.json()["data"]
    assert body["outcome"] == "assigned" and body["book_id"] == "desk-b"
    assert body["trader"] == "Mira Okafor" and body["version"] == 2
    row = {r["deal_key"]: r for r in _rows(client, who["head"])["deals"]}["ICE:9100001"]
    assert row["assigned"] == ["book", "trader"] and row["etrm_state"] == "provisional"
    assert row["change_reason"].startswith("assigned by head")

    # The same export again adds nothing; the rerun's correction keeps the assignment.
    again = _import(client, who["head"], "ice_deal_report_day1.csv").json()["data"]
    assert again["counts"]["new"] == 0 and again["counts"]["amended"] == 0
    rerun = _import(client, who["head"], "ice_deal_report_day1_rerun.csv").json()["data"]
    assert rerun["counts"]["duplicate"] >= 1
    with Session(engine) as session:
        current = session.query(CapturedDealRecord).filter_by(
            deal_key="ICE:9100001", superseded_at_utc=None).one()
        assert (current.trader, current.book_id) == ("Mira Okafor", "desk-b")
        event = session.query(AuditEventRecord).filter_by(action="deals.assign").one()
        assert "trader trader.a -> Mira Okafor" in event.detail
        assert "book desk-a -> desk-b" in event.detail

    # Desk A's trader no longer sees the trade, and cannot move one into a book not theirs.
    assert "ICE:9100001" not in {r["deal_key"] for r in _rows(client, who["trader.a"])["deals"]}
    refused = client.post(ASSIGN, json={"deal_key": "ICE:9100002", "book": "desk-b"},
                          headers=who["trader.a"])
    assert refused.status_code == 404 and refused.json()["detail"]["code"] == "book_not_in_scope"
    # Reading is not enough.
    assert client.post(ASSIGN, json={"deal_key": "ICE:9100002", "trader": "x"},
                       headers=who["viewer"]).status_code == 403
    empty = client.post(ASSIGN, json={"deal_key": "ICE:9100002"}, headers=who["trader.a"])
    assert empty.status_code == 422 and empty.json()["detail"]["code"] == "assignment_empty"


def test_a_booked_trade_keeps_the_etrms_trader_and_book_but_takes_a_decision(desk):  # noqa: F811
    engine, who, client = desk
    _import(client, who["trader.a"], "ice_deal_report_day1.csv")
    with Session(engine) as session:
        record = session.query(CapturedDealRecord).filter_by(
            deal_key="ICE:9100001", superseded_at_utc=None).one()
        record.booking_state, record.etrm_booking_id = "booked", "BK-77001"
        session.add(_opportunity("opp-1", books=["desk-a"]))
        session.add(_opportunity("opp-b", books=["desk-b"]))
        session.commit()

    booked = client.post(ASSIGN, json={"deal_key": "ICE:9100001", "trader": "Mira Okafor"},
                         headers=who["trader.a"])
    assert booked.status_code == 409
    assert booked.json()["detail"]["code"] == "trade_booked_in_etrm"

    # Only the caller's decisions are offered and can be linked.
    choices = _rows(client, who["trader.a"])["choices"]["decisions"]
    assert [(c["kind"], c["ref"]) for c in choices] == [("opportunity", "opp-1")]
    assert choices[0]["label"] == "TTF Dec over Jan for the storage book Dec-26"
    hidden = client.post(ASSIGN, json={"deal_key": "ICE:9100001", "decision_kind": "opportunity",
                                       "decision_ref": "opp-b"}, headers=who["trader.a"])
    assert hidden.status_code == 404 and hidden.json()["detail"]["code"] == "decision_not_found"

    linked = client.post(ASSIGN, json={"deal_key": "ICE:9100001", "decision_kind": "opportunity",
                                       "decision_ref": "opp-1"}, headers=who["trader.a"])
    assert linked.status_code == 200, linked.text
    row = {r["deal_key"]: r for r in _rows(client, who["trader.a"])["deals"]}["ICE:9100001"]
    assert row["decision"]["ref"] == "opp-1" and row["decision"]["linked_by"] == "trader.a"
    assert row["decision"]["label"] == "TTF Dec over Jan for the storage book Dec-26"
    assert row["etrm_state"] == "booked" and row["version"] == 1  # no new version

    cleared = client.post(ASSIGN, json={"deal_key": "ICE:9100001", "clear_decision": True},
                          headers=who["trader.a"])
    assert cleared.json()["data"]["decision"] is None
    with Session(engine) as session:
        details = {e.detail for e in session.query(AuditEventRecord).filter_by(
            action="deals.assign")}
        assert details == {"decision opportunity opp-1", "decision opportunity opp-1 cleared"}


def test_the_same_trade_twice_shows_until_a_trader_keeps_them_apart(desk):  # noqa: F811
    _engine, who, client = desk
    first = _record(client, who["trader.a"]).json()["data"]["deal_key"]
    # Kept both when recorded: not shown as the same trade twice.
    kept = _record(client, who["trader.a"], call_reference="line 1", keep_both=True)
    assert kept.status_code == 200, kept.text
    data = _rows(client, who["trader.a"])
    assert data["counts"]["same_twice"] == 0
    assert {tuple(r["kept_beside"]) for r in data["deals"]} == {
        (first,), (kept.json()["data"]["deal_key"],)}

    # Recorded at another price, then corrected to the same: the same trade twice?
    other = _record(client, who["trader.a"], price="31.50").json()["data"]["deal_key"]
    client.post("/api/desk/deals/manual", json={"book": "desk-a", "deal_key": other,
                                                "price": "31.40"}, headers=who["trader.a"])
    data = _rows(client, who["trader.a"])
    same = {r["deal_key"]: r["same_as"] for r in data["deals"]}
    assert first in same[other] and data["counts"]["same_twice"] == 3

    apart = client.post(ASSIGN, json={"deal_key": other,
                                      "keep_apart_from": same[other]}, headers=who["trader.a"])
    assert apart.status_code == 200, apart.text
    assert _rows(client, who["trader.a"])["counts"]["same_twice"] == 0


def test_a_ticketed_phone_trade_reassigned_says_to_make_the_ticket_again(desk):  # noqa: F811
    _engine, who, client = desk
    key = _record(client, who["trader.a"]).json()["data"]["deal_key"]
    made = client.post("/api/desk/deals/etrm-ticket", json={"deal_keys": [key]},
                       headers=who["trader.a"])
    assert made.status_code == 200, made.text
    moved = client.post(ASSIGN, json={"deal_key": key, "trader": "Jun Park"},
                        headers=who["trader.a"])
    assert moved.status_code == 200, moved.text
    assert moved.json()["data"]["ticket_made_before"] is True
    assert any("make it again" in w for w in moved.json()["meta"]["warnings"])
    row = {r["deal_key"]: r for r in _rows(client, who["trader.a"])["deals"]}[key]
    # Still a phone trade with its ticket record and call reference.
    assert row["origin"] == "phone" and row["etrm_state"] == "ticket_made"
    assert row["trader"] == "Jun Park" and row["call_reference"]
