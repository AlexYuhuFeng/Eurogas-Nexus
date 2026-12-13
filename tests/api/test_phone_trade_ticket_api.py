"""A phone trade recorded once, and its pre-filled ETRM ticket (D44, slice 2).

The trade is recorded once with the fields the ETRM books it with and the call reference; it is
provisional. A possible duplicate of the same day is answered with a warning the trader confirms.
The ETRM ticket (``etrm.ticket.v1``) carries our trade id in the external reference column, is
recorded on each trade and audited, and a second ticket needs ``again``. The ETRM's booking that
carries the id back makes the trade booked. Counterparties, traders and books are invented.
"""

from __future__ import annotations

import csv
import io

from sqlalchemy.orm import Session

from eurogas_nexus.db.models import AuditEventRecord, CapturedDealRecord
from eurogas_nexus.domain.deals.ticket import TICKET_CONTRACT
from tests.api.test_deal_capture_api import DAY, _import, desk  # noqa: F401

PHONE = {
    "book": "desk-a", "source": "phone", "call_reference": "line 3, 09:41 recorder 5521",
    "trade_time": "2026-11-26T09:41:00Z", "counterparty": "Northwind Gas Trading",
    "hub": "TTF", "product": "Dec-26", "side": "sell", "volume": "10", "volume_unit": "MW",
    "price": "31.40", "price_unit": "EUR/MWh", "physical": True,
}  # fmt: skip


def _record(client, headers, **changes):
    return client.post("/api/desk/deals/manual", json={**PHONE, **changes}, headers=headers)


def _blotter(client, headers):
    response = client.get("/api/desk/deals", params={"day": DAY.isoformat()}, headers=headers)
    assert response.status_code == 200, response.text
    return {row["deal_key"]: row for row in response.json()["data"]["deals"]}


def _ticket(client, headers, keys, *, again=False):
    return client.post("/api/desk/deals/etrm-ticket", json={"deal_keys": keys, "again": again},
                       headers=headers)


def test_a_phone_trade_is_recorded_once_with_the_etrm_fields_and_stays_provisional(desk):  # noqa: F811,E501
    engine, who, client = desk
    incomplete = client.post("/api/desk/deals/manual",
                             json={"book": "desk-a", "source": "phone", "hub": "TTF",
                                   "side": "buy"}, headers=who["trader.a"])
    assert incomplete.status_code == 422
    detail = incomplete.json()["detail"]
    assert detail["code"] == "phone_trade_incomplete"
    assert detail["fields"] == ["counterparty", "volume", "volume_unit", "price", "price_unit",
                                "period"]

    created = _record(client, who["trader.a"])
    assert created.status_code == 200, created.text
    data = created.json()["data"]
    assert data["origin"] == "phone" and data["outcome"] == "new"
    assert data["call_reference"] == PHONE["call_reference"]
    key = data["deal_key"]
    assert key.startswith("OTC:P-")
    row = _blotter(client, who["trader.a"])[key]
    assert row["origin"] == "phone" and row["booking_state"] == "provisional"
    assert row["etrm_state"] == "provisional" and row["ticket_id"] is None
    assert row["source"]["kind"] == "phone"
    assert row["source"]["call_reference"] == PHONE["call_reference"]
    assert row["trade_time_utc"].startswith("2026-11-26T09:41")
    assert row["trader"] == "trader.a"  # the person recording it, when no trader is named
    counts = client.get("/api/desk/deals", params={"day": DAY.isoformat()},
                        headers=who["trader.a"]).json()["data"]["counts"]
    assert counts["phone"] == 1 and counts["provisional"] == 1

    # A correction by hand keeps it a phone trade with its call reference.
    fixed = client.post("/api/desk/deals/manual",
                        json={"book": "desk-a", "deal_key": key, "price": "31.45"},
                        headers=who["trader.a"])
    assert fixed.status_code == 200 and fixed.json()["data"]["outcome"] == "amended"
    with Session(engine) as session:
        current = session.query(CapturedDealRecord).filter_by(
            deal_key=key, superseded_at_utc=None).one()
        assert current.origin == "phone" and current.call_reference == PHONE["call_reference"]
        audit = session.query(AuditEventRecord).filter_by(action="deals.phone").all()
        assert {event.outcome for event in audit} == {"new", "amended"}


def test_the_same_trade_twice_is_a_warning_the_trader_confirms(desk):  # noqa: F811
    engine, who, client = desk
    first = _record(client, who["trader.a"]).json()["data"]["deal_key"]
    # Same counterparty, side, hub, period, volume (5 MW is 120 MWh/d) and price, another call.
    again = _record(client, who["trader.a"], call_reference="line 1, 09:50",
                    volume="240", volume_unit="MWh/d", counterparty="northwind gas trading")
    assert again.status_code == 409
    detail = again.json()["detail"]
    assert detail["code"] == "possible_duplicate_trade"
    assert [trade["deal_key"] for trade in detail["trades"]] == [first]
    assert len(_blotter(client, who["trader.a"])) == 1  # nothing stored before the trader says

    # Another price is another trade: no warning.
    other = _record(client, who["trader.a"], price="31.50")
    assert other.status_code == 200, other.text

    kept = _record(client, who["trader.a"], call_reference="line 1, 09:50", keep_both=True)
    assert kept.status_code == 200, kept.text
    body = kept.json()
    assert body["data"]["kept_beside"] == [first]
    assert any("possible duplicate" in warning for warning in body["meta"]["warnings"])
    assert len(_blotter(client, who["trader.a"])) == 3
    with Session(engine) as session:
        event = session.query(AuditEventRecord).filter_by(
            action="deals.phone", resource=f"deal:{body['data']['deal_key']}").one()
        assert f"kept beside the possible duplicate {first}" in event.detail


def test_the_etrm_ticket_carries_our_id_is_recorded_on_the_trade_and_made_once(desk):  # noqa: F811,E501
    engine, who, client = desk
    key = _record(client, who["trader.a"]).json()["data"]["deal_key"]
    made = _ticket(client, who["trader.a"], [key])
    assert made.status_code == 200, made.text
    ticket = made.json()["data"]
    assert ticket["contract_id"] == "etrm.ticket.v1" and ticket["channel"] == "file"
    assert ticket["file_name"].startswith("etrm-ticket-") and ticket["file_name"].endswith(".csv")
    assert ticket["again"] is False and ticket["made_by"] == "trader.a"
    rows = list(csv.DictReader(io.StringIO(ticket["content"])))
    assert tuple(rows[0]) == TICKET_CONTRACT.headers
    assert len(rows) == 1
    row = rows[0]
    assert row["external_reference"] == key and row["ticket_id"] == ticket["ticket_id"]
    assert row["resent"] == "NO" and row["source"] == "PHONE"
    assert (row["side"], row["hub"], row["product"], row["quantity"], row["quantity_unit"],
            row["price"], row["price_unit"], row["currency"]) == (
        "SELL", "TTF", "Dec-26", "10", "MW", "31.4", "EUR/MWh", "EUR")
    assert row["delivery_start"] == "2026-12-01" and row["delivery_end"] == "2026-12-31"
    assert row["total_mwh"] == "7440" and row["physical"] == "YES"
    assert row["trade_time"] == "2026-11-26T09:41:00Z"
    assert row["counterparty"] == "Northwind Gas Trading"
    assert row["call_reference"] == PHONE["call_reference"]

    shown = _blotter(client, who["trader.a"])[key]
    assert shown["etrm_state"] == "ticket_made"
    assert shown["booking_state"] == "provisional"  # a ticket made is not a booking
    assert shown["ticket_file_name"] == ticket["file_name"] and shown["tickets_made"] == 1
    assert shown["ticket_made_by"] == "trader.a" and shown["ticket_made_at_utc"]

    twice = _ticket(client, who["trader.a"], [key])
    assert twice.status_code == 409
    detail = twice.json()["detail"]
    assert detail["code"] == "ticket_already_made"
    assert detail["trades"][0]["ticket_file_name"] == ticket["file_name"]

    resent = _ticket(client, who["trader.a"], [key], again=True)
    assert resent.status_code == 200, resent.text
    second = resent.json()
    assert second["data"]["again"] is True and second["data"]["trades"][0]["resent"] is True
    assert any("made again" in warning for warning in second["meta"]["warnings"])
    assert list(csv.DictReader(io.StringIO(second["data"]["content"])))[0]["resent"] == "YES"
    assert _blotter(client, who["trader.a"])[key]["tickets_made"] == 2
    with Session(engine) as session:
        events = session.query(AuditEventRecord).filter_by(action="deals.etrm_ticket").all()
        assert sorted(event.outcome for event in events) == ["made", "made_again"]
        assert all(event.resource == f"deal:{key}" for event in events)
        assert any(ticket["file_name"] in event.detail for event in events)

    # A correction keeps the record of the ticket: the ETRM already has one.
    client.post("/api/desk/deals/manual", json={"book": "desk-a", "deal_key": key,
                                                "price": "31.45"}, headers=who["trader.a"])
    assert _blotter(client, who["trader.a"])[key]["etrm_state"] == "ticket_made"


def test_only_a_live_provisional_phone_trade_in_your_books_gets_a_ticket(desk):  # noqa: F811
    engine, who, client = desk
    _import(client, who["trader.a"], "ice_deal_report_day1.csv")
    key = _record(client, who["trader.a"]).json()["data"]["deal_key"]
    refused = _ticket(client, who["trader.a"], [key, "ICE:9100001"])
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["code"] == "ticket_trade_not_eligible"
    assert detail["trades"] == [{"deal_key": "ICE:9100001", "reason": "not_a_phone_trade"}]
    assert _blotter(client, who["trader.a"])[key]["ticket_id"] is None  # nothing recorded

    other_book = _ticket(client, who["trader.b"], [key])
    assert other_book.status_code == 404
    assert other_book.json()["detail"]["code"] == "deal_not_found"
    assert _ticket(client, who["viewer"], [key]).status_code == 403
    assert client.post("/api/desk/deals/etrm-ticket", json={"deal_keys": []},
                       headers=who["trader.a"]).status_code == 422

    cancelled = client.post("/api/desk/deals/manual",
                            json={"book": "desk-a", "deal_key": key, "status": "cancelled"},
                            headers=who["trader.a"])
    assert cancelled.status_code == 200
    gone = _ticket(client, who["trader.a"], [key]).json()["detail"]
    assert gone["trades"] == [{"deal_key": key, "reason": "cancelled"}]


def test_the_etrms_booking_of_the_ticket_pairs_on_our_id_and_the_trade_is_booked(desk):  # noqa: F811,E501
    engine, who, client = desk
    key = _record(client, who["trader.a"]).json()["data"]["deal_key"]
    content = _ticket(client, who["trader.a"], [key]).json()["data"]["content"]
    row = next(csv.DictReader(io.StringIO(content)))
    # The ETRM booked the ticket and exports it with our id in its external reference.
    bookings = (
        "booking_id,book_id,trade_date,trade_time,hub,side,delivery_start,delivery_end,"
        "quantity,quantity_unit,price,price_unit,counterparty,trader,external_reference\r\n"
        f"E-501,{row['book_id']},{row['trade_date']},{row['trade_time']},{row['hub']},"
        f"{row['side']},{row['delivery_start']},{row['delivery_end']},{row['quantity']},"
        f"{row['quantity_unit']},{row['price']},{row['price_unit']},{row['counterparty']},"
        f"{row['trader']},{row['external_reference']}\r\n"
    )
    read = client.post("/api/desk/deals/etrm-bookings", params={"file_name": "bookings.csv"},
                       content=bookings.encode(),
                       headers={**who["trader.a"], "Content-Type": "text/csv"})
    assert read.status_code == 200, read.text
    shown = _blotter(client, who["trader.a"])[key]
    assert shown["booking_state"] == "booked" and shown["etrm_booking_id"] == "E-501"
    assert shown["etrm_state"] == "booked"
    found = client.get("/api/desk/deals/etrm-bookings", params={"day": DAY.isoformat()},
                       headers=who["trader.a"]).json()["data"]
    assert found["differences"] == []  # booked as recorded: nothing to look at
    booked = _ticket(client, who["trader.a"], [key], again=True).json()["detail"]
    assert booked["trades"] == [{"deal_key": key, "reason": "booked"}]


def test_the_ticket_contract_is_listed_with_the_formats(desk):  # noqa: F811
    _engine, who, client = desk
    data = client.get("/api/desk/deals/formats", headers=who["trader.a"]).json()["data"]
    contract = data["ticket_contract"]
    assert contract["contract_id"] == "etrm.ticket.v1"
    names = [column["name"] for column in contract["columns"]]
    assert names[:2] == ["ticket_id", "external_reference"]
