"""Trades provisional until the ETRM books them (D44, trade capture slice 1).

The ETRM's bookings are read once through ``etrm.bookings.v1`` and stored; each booking
replaces its provisional trade, matched one to one on the Nexus id the ETRM carries, else on
the venue's reference. Only what does not match is an open difference; the ETRM wins when a
person takes its booking. The close needs a note only when open differences remain.

Fixtures are invented trades and bookings (``tests/fixtures/deal_capture``).
"""

from __future__ import annotations

import io
from decimal import Decimal

import pypdf
import pytest
from sqlalchemy.orm import Session

from eurogas_nexus.db.models import AuditEventRecord, CapturedDealRecord, EtrmBookingRecord
from tests.api.test_deal_capture_api import DAY, FIXTURES, _import, desk  # noqa: F401

BOOKINGS = "etrm_bookings_day1.csv"


def _read_bookings(client, headers, name=BOOKINGS, content=None):
    return client.post("/api/desk/deals/etrm-bookings", params={"file_name": name},
                       content=content if content is not None else (FIXTURES / name).read_bytes(),
                       headers={**headers, "Content-Type": "text/csv"})


def _open(client, headers):
    response = client.get("/api/desk/deals/etrm-bookings", params={"day": DAY.isoformat()},
                          headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _captured(client, headers):
    _import(client, headers, "ice_deal_report_day1.csv")
    _import(client, headers, "desk_csv_day1.csv")


def test_every_captured_trade_is_provisional_until_the_etrm_books_it(desk):  # noqa: F811
    engine, who, client = desk
    _captured(client, who["trader.a"])
    blotter = client.get("/api/desk/deals", params={"day": DAY.isoformat()},
                         headers=who["trader.a"]).json()["data"]
    assert {row["booking_state"] for row in blotter["deals"]} == {"provisional"}
    # The ICE report's four trades (Henry Hub's among them) and the desk file's two.
    assert blotter["counts"]["provisional"] == 6
    assert blotter["status"]["provisional"] == 6
    before = _open(client, who["trader.a"])
    assert before["read"] is None and before["counts"]["not_booked"] == 6

    read = _read_bookings(client, who["trader.a"])
    assert read.status_code == 200, read.text
    data = read.json()["data"]
    report = data["import"]
    # The other book's row is not read by a trader of desk-a, and says why.
    assert [item["reason_code"] for item in report["refused"]] == ["book_unknown"]
    assert report["created"] == 5 and report["committed"] is True
    assert data["days"] == [DAY.isoformat()]
    with Session(engine) as session:
        stored = {row.booking_id: row for row in session.query(EtrmBookingRecord).all()}
        assert set(stored) == {"E-1", "E-2", "E-3", "E-7", "E-9"}
        assert stored["E-7"].status == "cancelled"
        # Exact decimals, the hub's own units: 2000 th/d over Q1-27 in MWh.
        assert stored["E-2"].total_mwh == Decimal("5275.279263")
        assert stored["E-2"].price_unit == "GBp/th"
        booked = {row.deal_key: row for row in session.query(CapturedDealRecord).filter(
            CapturedDealRecord.superseded_at_utc.is_(None)).all()}
    # Matched on the Nexus id, and on the venue's reference: booked, with when.
    assert booked["ICE:9100001"].booking_state == "booked"
    assert booked["ICE:9100001"].etrm_booking_id == "E-1"
    assert booked["ICE:9100001"].booked_at_utc.isoformat().startswith("2026-11-26T09:40")
    assert booked["ICE:9100002"].etrm_booking_id == "E-2"
    assert booked["BROKER:B-2611-01"].booking_state == "booked"  # booked, though it differs
    assert booked["ICE:9100004"].booking_state == "provisional"

    found = _open(client, who["trader.a"])
    assert found["read"]["file_name"] == BOOKINGS and found["read"]["bookings"] == 4
    assert found["read"]["cancelled"] == 1
    kinds = sorted((d["kind"], d["deal_key"] or d["etrm_booking_id"])
                   for d in found["differences"])
    # Only what does not match: the two agreeing pairs are not listed.
    assert kinds == [
        ("etrm_only", "E-9"),
        ("field_differs", "BROKER:B-2611-01"),
        ("not_booked", "BROKER:B-2611-02"),
        ("not_booked", "ICE:9100003"),
        ("not_booked", "ICE:9100004"),
    ]
    differs = next(d for d in found["differences"] if d["kind"] == "field_differs")
    assert differs["matched_by"] == "nexus_id" and differs["can_take"] is True
    assert differs["fields"] == [{"field": "volume", "ours": "7440", "etrm": "7750",
                                  "unit": "MWh"}]
    assert found["booked"] == 3 and found["provisional"] == 3
    assert found["counts"] == {"field_differs": 1, "not_booked": 3, "etrm_only": 1}

    # The same file again changes nothing.
    again = _read_bookings(client, who["trader.a"]).json()["data"]["import"]
    assert again["unchanged"] == 5 and again["created"] == again["updated"] == 0


def test_taking_the_etrms_booking_makes_the_etrm_win_and_keeps_the_earlier_version(desk):  # noqa: F811,E501
    engine, who, client = desk
    _captured(client, who["trader.a"])
    _read_bookings(client, who["trader.a"])
    found = _open(client, who["trader.a"])
    differs = next(d for d in found["differences"] if d["kind"] == "field_differs")
    only = next(d for d in found["differences"] if d["kind"] == "etrm_only")
    unbooked = next(d for d in found["differences"] if d["kind"] == "not_booked")

    nothing = client.post("/api/desk/deals/etrm-bookings/take",
                          json={"day": DAY.isoformat(), "difference_id": unbooked["id"]},
                          headers=who["trader.a"])
    assert nothing.status_code == 409 and nothing.json()["detail"]["code"] == "nothing_to_take"
    viewer = client.post("/api/desk/deals/etrm-bookings/take",
                         json={"day": DAY.isoformat(), "difference_id": differs["id"]},
                         headers=who["viewer"])
    assert viewer.status_code == 403

    taken = client.post("/api/desk/deals/etrm-bookings/take",
                        json={"day": DAY.isoformat(), "difference_id": differs["id"]},
                        headers=who["trader.a"])
    assert taken.status_code == 200, taken.text
    assert taken.json()["data"]["outcome"] == "amended"
    twice = client.post("/api/desk/deals/etrm-bookings/take",
                        json={"day": DAY.isoformat(), "difference_id": differs["id"]},
                        headers=who["trader.a"])
    assert twice.status_code == 404
    assert twice.json()["detail"]["code"] == "difference_not_open"
    added = client.post("/api/desk/deals/etrm-bookings/take",
                        json={"day": DAY.isoformat(), "difference_id": only["id"]},
                        headers=who["trader.a"])
    assert added.status_code == 200, added.text
    assert added.json()["data"]["deal_key"] == "ETRM:E-9"

    with Session(engine) as session:
        versions = session.query(CapturedDealRecord).filter_by(
            deal_key="BROKER:B-2611-01").order_by(CapturedDealRecord.version).all()
        assert [v.volume for v in versions] == [Decimal("240"), Decimal("250")]
        assert versions[0].superseded_at_utc is not None  # the earlier version is kept
        assert versions[1].origin == "etrm" and versions[1].booking_state == "booked"
        assert versions[1].trader == "trader.a"
        assert "the ETRM's booking E-3 taken by trader.a" in versions[1].change_reason
        new = session.query(CapturedDealRecord).filter_by(deal_key="ETRM:E-9").one()
        assert new.booking_state == "booked" and new.etrm_booking_id == "E-9"
        assert new.total_mwh == Decimal("3100") and new.counterparty == "Example Energy GmbH"
        actions = [row.action for row in session.query(AuditEventRecord).all()]
    assert actions.count("deals.etrm_booking.take") == 2
    assert "deals.etrm_bookings" in actions and "import.etrm.bookings.v1" in actions

    after = _open(client, who["trader.a"])
    assert sorted(d["kind"] for d in after["differences"]) == ["not_booked"] * 3
    row = next(r for r in client.get("/api/desk/deals", params={"day": DAY.isoformat()},
                                     headers=who["trader.a"]).json()["data"]["deals"]
               if r["deal_key"] == "ETRM:E-9")
    assert row["source"] == {"kind": "etrm", "booking_id": "E-9", "entered_by": "trader.a"}
    assert row["booking_state"] == "booked" and row["etrm_booking_id"] == "E-9"


def test_the_close_needs_a_note_only_with_open_differences_and_the_pack_names_them(desk):  # noqa: F811,E501
    engine, who, client = desk
    _captured(client, who["trader.a"])
    _read_bookings(client, who["trader.a"])
    refused = client.post("/api/desk/deals/close", json={"day": DAY.isoformat()},
                          headers=who["trader.a"])
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "close_note_required"
    assert refused.json()["detail"]["open_differences"] == 5
    old_shape = client.post("/api/desk/deals/close", json={
        "day": DAY.isoformat(), "etrm_file_name": "e.csv", "etrm_csv": "x", "note": "n"},
        headers=who["trader.a"])
    assert old_shape.status_code == 422
    assert old_shape.json()["detail"]["code"] == "close_takes_no_etrm_file"
    assert old_shape.json()["detail"]["fields"] == ["etrm_file_name", "etrm_csv"]

    closed = client.post("/api/desk/deals/close", json={
        "day": DAY.isoformat(), "note": "E-9 is a late broker trade; B-2611 to be booked"},
        headers=who["trader.a"])
    assert closed.status_code == 200, closed.text
    data = closed.json()["data"]
    assert data["differences"] == 5 and data["provisional"] == 3
    status = client.get("/api/desk/deals", params={"day": DAY.isoformat()},
                        headers=who["trader.a"]).json()["data"]["status"]
    assert status["closed"] is True and status["label"] is None
    assert status["closes"][0]["etrm_file_name"] == BOOKINGS
    assert status["provisional"] == 3
    with Session(engine) as session:
        events = [row for row in session.query(AuditEventRecord).all()
                  if row.action == "deals.day.close"]
        assert len(events) == 1 and "5 open difference(s)" in events[0].detail

    pdf = client.get("/api/desk/deals/pack", params={
        "day": DAY.isoformat(), "kind": "risk", "language": "en", "format": "pdf"},
        headers=who["head"])
    assert pdf.status_code == 200, pdf.text
    text = "".join(page.extract_text() for page in pypdf.PdfReader(
        io.BytesIO(pdf.content)).pages)
    assert "against the ETRM's bookings" in text
    for named in ("ICE:9100003", "ICE:9100004", "BROKER:B-2611-02", "E-9", "BROKER:B-2611-01"):
        assert named in text
    assert "not booked in the ETRM" in text and "booked in the ETRM only" in text


def test_a_close_with_every_trade_booked_needs_no_note(desk):  # noqa: F811
    _engine, who, client = desk
    _import(client, who["trader.a"], "ice_deal_report_day1.csv")
    lines = (FIXTURES / BOOKINGS).read_text(encoding="utf-8").splitlines()
    header = lines[0]
    e1, e2 = lines[1], lines[2]
    e3 = ("E-HH,2026-11-26,,desk-a,HH,BUY,2027-01-01,2027-01-31,10000,MMBtu,4.10,USD/MMBtu,"
          ",trader.b,ICE:9100003,,,,")
    e4 = ("E-4,2026-11-26,,desk-a,TTF,SELL,2027-01-01,2027-12-31,1,MW,29.80,EUR/MWh,"
          ",trader.b,ICE:9100004,,,,")
    read = _read_bookings(client, who["trader.a"],
                          content="\n".join([header, e1, e2, e3, e4, ""]).encode())
    assert read.status_code == 200, read.text
    found = _open(client, who["trader.a"])
    assert found["differences"] == [] and found["booked"] == 4
    closed = client.post("/api/desk/deals/close", json={"day": DAY.isoformat()},
                         headers=who["trader.a"])
    assert closed.status_code == 200, closed.text
    assert closed.json()["data"]["differences"] == 0
    assert closed.json()["data"]["provisional"] == 0


def test_a_booking_read_before_the_trade_is_captured_books_it_on_capture(desk):  # noqa: F811
    engine, who, client = desk
    assert _read_bookings(client, who["trader.a"]).status_code == 200
    assert _open(client, who["trader.a"])["counts"]["etrm_only"] == 4
    _import(client, who["trader.a"], "ice_deal_report_day1.csv")
    with Session(engine) as session:
        row = session.query(CapturedDealRecord).filter_by(
            deal_key="ICE:9100001", superseded_at_utc=None).one()
        assert row.booking_state == "booked" and row.etrm_booking_id == "E-1"


@pytest.mark.parametrize("bad, code", [
    ("E-X,2026-11-26,,desk-a,HENRY,BUY,2026-12-01,2026-12-31,5,MW,31,EUR/MWh,,,,,,,",
     "hub_unknown"),
    ("E-Y,2026-11-26,,desk-a,TTF,BUY,2026-12-31,2026-12-01,5,MW,31,EUR/MWh,,,,,,,",
     "period_reversed"),
])
def test_an_unreadable_booking_is_reported_with_its_reason(desk, bad, code):  # noqa: F811
    _engine, who, client = desk
    header = (FIXTURES / BOOKINGS).read_text(encoding="utf-8").splitlines()[0]
    response = _read_bookings(client, who["trader.a"], content=f"{header}\n{bad}\n".encode())
    assert response.status_code == 200, response.text
    refused = response.json()["data"]["import"]["refused"]
    assert [item["reason_code"] for item in refused] == [code]
    assert response.json()["meta"]["warnings"]


def test_the_deprecated_end_of_day_check_still_answers_and_says_it_is_deprecated(desk):  # noqa: F811,E501
    _engine, who, client = desk
    _captured(client, who["trader.a"])
    response = client.post("/api/desk/deals/eod-check",
                           params={"day": DAY.isoformat(), "file_name": "etrm.csv"},
                           content=(FIXTURES / "etrm_export_day1.csv").read_bytes(),
                           headers={**who["trader.a"], "Content-Type": "text/csv"})
    assert response.status_code == 200, response.text
    assert any(w.startswith("DEPRECATED") for w in response.json()["meta"]["warnings"])


def test_the_entry_sheet_keeps_a_trade_until_the_etrm_books_it(desk):  # noqa: F811
    _engine, who, client = desk
    _captured(client, who["trader.a"])

    def sheet():
        response = client.get("/api/desk/deals/etrm-sheet",
                              params={"day": DAY.isoformat(), "format": "csv"},
                              headers=who["trader.a"])
        assert response.status_code == 200, response.text
        return response.content.decode("utf-8-sig")

    before = sheet()
    assert all(ref in before for ref in ("9100001", "9100002", "9100004",
                                         "B-2611-01", "B-2611-02"))
    assert _read_bookings(client, who["trader.a"]).status_code == 200
    after = sheet()
    # Booked by the ETRM (one of them with a difference, settled on Close): off the sheet.
    assert not any(ref in after for ref in ("9100001", "9100002", "B-2611-01"))
    # Not booked yet: still on the sheet, so nothing is missed.
    assert "9100004" in after and "B-2611-02" in after
