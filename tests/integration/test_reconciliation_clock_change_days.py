"""The scheduler's reconciliation is quiet on the clock-change gas days for a MW month.

A 100 MW month delivers 2,500 MWh on the 25-hour gas day and 2,300 MWh on the 23-hour one;
the nomination and the TSO's match say the same. Split equally per gas day the deal read
2,403.226 (October) and 2,396.774 (March) MWh, a false break over the 1 MWh tolerance on
every day of both months. Invented deal, counterparty and book.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.application.gas_day_reconciliation import reconciliation
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import GasDayNominationEventRecord, ScreenOrderObservationRecord
from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date
from eurogas_nexus.security.identity import AuthenticatedPrincipal

COUNTERPARTY = "Invented Gas Trading BV"


def _caller() -> Caller:
    return Caller(AuthenticatedPrincipal(
        principal_id="p-scheduler", name="scheduler", principal_type="USER", role="ANALYST",
        status="ACTIVE", data_scopes=("*",), roles=("ANALYST",),
    ))


def _month(first: date) -> tuple[date, date]:
    after = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first, after - timedelta(days=1)


def _seed(session: Session, first: date, last: date, total_mwh: float, days: list[date]) -> None:
    session.add(ScreenOrderObservationRecord(
        order_observation_id="etrm-INV-1", provider_id="ETRM", venue="ETRM",
        account_label=COUNTERPARTY, external_order_id="INV-1", side="BUY", order_type="TRADE",
        hub="TTF", product="ETRM", contract_code="INV-1",
        delivery_start_utc=gas_day_start_for_date(first),
        delivery_end_utc=gas_day_start_for_date(last + timedelta(days=1)),
        price=30.0, currency="EUR", unit="EUR/MWh", quantity_mwh=total_mwh,
        filled_quantity_mwh=total_mwh, remaining_quantity_mwh=0.0, status="FILLED",
        observed_at_utc=datetime(first.year, first.month, 1, tzinfo=UTC) - timedelta(days=20),
        source_system="ETRM", source_reference="invented", book_id="book-inv",
        research_only=True, human_review_required=True,
    ))
    for day in days:
        hours = (gas_day_start_for_date(day + timedelta(days=1))
                 - gas_day_start_for_date(day)).total_seconds() / 3600
        mwh = 100.0 * hours  # what 100 MW delivers in this gas day
        sent = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(hours=10)
        for k, status in enumerate(("sent", "confirmed")):
            session.add(GasDayNominationEventRecord(
                event_id=f"ev-{day}-{k}", gas_day=day, line_ref="trade:INV-1", hub="TTF",
                book_id="book-inv", step="nomination", status=status, quantity_mwh=mwh,
                origin="import", recorded_by="test", source_system="invented-scheduling",
                recorded_at_utc=sent + timedelta(minutes=30 * k), counterparty=COUNTERPARTY,
                direction="in",
            ))
    session.commit()


@pytest.mark.parametrize(
    ("month_start", "clock_day", "clock_mwh"),
    [(date(2026, 10, 1), date(2026, 10, 24), 2_500), (date(2026, 3, 1), date(2026, 3, 28), 2_300)],
)
def test_no_break_on_the_clock_change_gas_day_or_its_neighbours(
    tmp_path, monkeypatch, month_start, clock_day, clock_mwh
):
    first, last = _month(month_start)
    hours = (gas_day_start_for_date(last + timedelta(days=1))
             - gas_day_start_for_date(first)).total_seconds() / 3600
    url = f"sqlite+pysqlite:///{(tmp_path / 'recon.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    days = [clock_day - timedelta(days=1), clock_day, clock_day + timedelta(days=1)]
    with Session(engine) as session:
        _seed(session, first, last, 100.0 * hours, days)
        for day in days:
            now = datetime(day.year, day.month, day.day, 8, tzinfo=UTC)
            payload = reconciliation(session, _caller(), day, now=now)
            (group,) = payload["groups"]
            expected = clock_mwh if day == clock_day else 2_400
            assert group["traded"]["mwh"] == expected, day
            assert group["state"] == "matched", (day, group)
            assert payload["breaks"] == [], day
