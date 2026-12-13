"""The term bank's own rules: term types, revisions, the methodology and the ledger.

Quantities are invented. No calendar dependence: every date is fixed in the test.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from eurogas_nexus.domain.contracts.term_bank import (
    Revision,
    TermError,
    check_key,
    ledger,
    methodology,
    state,
    validate,
)

CONFIRMED = {
    "daily_contract_quantity": {"value": "100", "unit": "MWh/d"},
    "delivery_tolerance": {"pct": "10"},
    "take_or_pay": {"pct": "90", "period": "month"},
    "make_up": {"within_years": 1, "recovered_above": "take_or_pay_quantity"},
}


def _days(first: date, last: date):
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def test_parameters_are_typed_and_keys_fit_the_type() -> None:
    assert validate("take_or_pay", {"pct": 85, "period": "gas_year"}) == {
        "pct": "85", "period": "gas_year"}
    with pytest.raises(TermError, match="pct"):
        validate("take_or_pay", {"pct": 120, "period": "gas_year"})
    with pytest.raises(TermError):
        validate("daily_contract_quantity", {"value": 10, "unit": "GJ/d"})
    with pytest.raises(TermError):
        validate("governing_law", {"text": "English law", "extra": 1})
    check_key("force-majeure-2", "force_majeure")
    with pytest.raises(TermError, match="one"):
        check_key("top-2", "take_or_pay")
    with pytest.raises(TermError):
        check_key("take_or_pay", "other")
    with pytest.raises(TermError):
        check_key("x", "price_cap")


def test_a_proposal_waits_beside_the_term_in_force_until_a_person_decides() -> None:
    def rev(n, status, pct):
        return Revision("take_or_pay", "take_or_pay", n, status,
                        {"pct": pct, "period": "month"}, "document")

    walked = state([rev(1, "proposed", "80")])
    assert walked.in_force is None and walked.pending.revision == 1
    walked = state([rev(1, "proposed", "80"), rev(2, "confirmed", "80"),
                    rev(3, "proposed", "85")])
    assert walked.in_force.revision == 2 and walked.pending.revision == 3
    walked = state([rev(1, "confirmed", "80"), rev(2, "proposed", "85"),
                    rev(3, "rejected", "85")])
    assert walked.in_force.revision == 1 and walked.pending is None
    walked = state([rev(1, "confirmed", "80"), rev(2, "removed", "80")])
    assert walked.in_force is None and walked.removed


def test_the_methodology_is_written_from_the_confirmed_terms() -> None:
    steps = {item["calculation"]: item for item in methodology(CONFIRMED)}
    assert set(steps) == {"tolerance_band", "take_or_pay", "make_up"}
    assert "90%" in steps["take_or_pay"]["words"]
    assert "each calendar month" in steps["take_or_pay"]["words"]
    assert "100 MWh/d" in steps["take_or_pay"]["words"]
    assert all(item["ready"] for item in steps.values())
    waiting = {item["calculation"]: item for item in methodology(
        {"take_or_pay": CONFIRMED["take_or_pay"]})}
    assert waiting["take_or_pay"]["waits_for"] == ["daily_contract_quantity"]
    for item in methodology(CONFIRMED):
        for word in ("must", "maximum", "bid at most"):
            assert word not in item["words"].casefold()


def test_take_or_pay_shortfall_and_make_up_by_month() -> None:
    # November: 30 days x 100 = 3,000; floor 2,700; 80 a day taken = 2,400: shortfall 300.
    # December: 31 x 100 = 3,100; floor 2,790; 100 a day = 3,100: 310 above the floor, so the
    # 300 of November's make-up is taken. January is running.
    allocated = {day: Decimal(80) for day in _days(date(2026, 11, 1), date(2026, 11, 30))}
    allocated.update({day: Decimal(100) for day in _days(date(2026, 12, 1), date(2026, 12, 31))})
    allocated.update({day: Decimal(100) for day in _days(date(2027, 1, 1), date(2027, 1, 9))})
    out = ledger(CONFIRMED, period_start=date(2026, 11, 1), period_end=date(2027, 3, 31),
                 allocated_mwh=allocated, first=date(2026, 11, 28), last=date(2026, 12, 2),
                 today=date(2027, 1, 10))
    november, december, january = out["periods"]
    assert november["shortfall"] == "300.000" and november["status"] == "over"
    assert december["shortfall"] == "0.000" and december["make_up_taken"] == "300.000"
    assert january["status"] == "running" and january["shortfall"] is None
    assert "still to take" in january["reading"]
    assert out["make_up"]["balance"] == "0.000"
    assert len(out["periods"]) == 3  # February has not started
    assert [row["band_reading"] for row in out["days"]][:2] == [
        "below the band by 10.000", "below the band by 10.000"]
    assert out["days"][-1]["band_reading"] == "within the band"


def test_a_period_with_a_missing_allocation_forms_no_shortfall() -> None:
    allocated = {day: Decimal(100) for day in _days(date(2026, 11, 1), date(2026, 11, 30))}
    del allocated[date(2026, 11, 17)]
    out = ledger(CONFIRMED, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30),
                 allocated_mwh=allocated, first=date(2026, 11, 1), last=date(2026, 11, 2),
                 today=date(2026, 12, 3))
    assert out["periods"][0]["shortfall"] is None
    assert "2026-11-17" in out["periods"][0]["reading"]


def test_make_up_lapses_after_its_years() -> None:
    terms = {**CONFIRMED, "take_or_pay": {"pct": "50", "period": "gas_year"},
             "make_up": {"within_years": 1, "recovered_above": "contract_quantity"}}
    first = date(2024, 10, 1)
    allocated = {day: Decimal(0) for day in _days(first, date(2025, 9, 30))}
    out = ledger(terms, period_start=first, period_end=date(2027, 9, 30),
                 allocated_mwh=allocated, first=first, last=first, today=date(2026, 12, 3))
    assert out["periods"][0]["shortfall"] == "18250.000"  # 365 x 100 x 50%
    assert out["make_up"]["lapsed"] == "18250.000"
    assert out["make_up"]["balance"] == "0.000"


def test_therms_are_read_through_the_unit_authority() -> None:
    terms = {"daily_contract_quantity": {"value": "10000", "unit": "th/d"}}
    out = ledger(terms, period_start=date(2026, 12, 1), period_end=date(2026, 12, 31),
                 allocated_mwh={}, first=date(2026, 12, 1), last=date(2026, 12, 1),
                 today=date(2026, 12, 3))
    assert out["days"][0]["contract_quantity"] == "293.071"
    assert out["missing"] == ["take_or_pay"]
