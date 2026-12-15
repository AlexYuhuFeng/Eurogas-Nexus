"""A price book read a delivery month at a time answers as the book read whole (what-if speed).

The whole-book run asks the prices of its own gas days and months, one or two delivery months
of a 400-day look-back; ``open_monthly_price_book`` reads the observations of a month when a
price starting in it is first asked. Every answer must be the full book's.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from eurogas_nexus.application.price_resolver import (
    LONGEST_STRIP_DAYS,
    PriceBook,
    _MonthlyPriceBook,
)
from eurogas_nexus.domain.market.price_resolution import (
    LIVE_TICK,
    SETTLEMENT,
    PriceCandidate,
    strip_kind,
)

NOW = datetime(2026, 12, 15, 9, 42, tzinfo=UTC)


def _candidates() -> list[PriceCandidate]:
    out: list[PriceCandidate] = []
    first = date(2026, 9, 1)
    for hub in ("TTF", "NBP"):
        for offset in range(150):
            day = first + timedelta(days=offset)
            observed = datetime.combine(day - timedelta(days=1), datetime.min.time(), UTC)
            if observed > NOW:
                continue
            # A day-ahead close, a weekend, a balance of month and the month, observed daily.
            out.append(_close(hub, day, day + timedelta(days=1), 40 + offset * 0.1, observed))
            if day.weekday() == 5:
                out.append(_close(hub, day, day + timedelta(days=2), 41 + offset * 0.1, observed))
            month_end = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
            if day.day > 1:
                out.append(_close(hub, day, month_end, 42 + offset * 0.1, observed))
            following = month_end
            after = (following.replace(day=28) + timedelta(days=4)).replace(day=1)
            out.append(_close(hub, following, after, 43 + offset * 0.1, observed))
        out.append(
            PriceCandidate(
                hub=hub, period_start=date(2026, 12, 16), period_end=date(2026, 12, 17),
                kind=LIVE_TICK, value=70.0, unit="EUR/MWh", source_system="Trayport",
                as_of_utc=NOW - timedelta(minutes=3), reference=f"tick-{hub}", bid=69.9,
                ask=70.1, state="current", detail="venue",
            )
        )
    return out


def _close(hub, start, end, value, observed) -> PriceCandidate:
    return PriceCandidate(
        hub=hub, period_start=start, period_end=end, kind=SETTLEMENT, value=round(value, 3),
        unit="EUR/MWh", source_system="EEX", as_of_utc=observed,
        reference=f"{hub}-{start}-{end}-{observed:%Y%m%d}", detail="settlement",
    )


def test_every_answer_is_the_full_books() -> None:
    held = _candidates()
    reads: list[tuple[date, date]] = []

    def loader(first: date, after: date) -> list[PriceCandidate]:
        reads.append((first, after))
        return [c for c in held if first <= c.period_start < after]

    full = PriceBook(now=NOW, candidates=list(held))
    monthly = _MonthlyPriceBook(now=NOW, candidates=[], loader=loader)
    asked = 0
    for hub in ("TTF", "NBP", "THE"):
        for offset in range(-20, 40):
            day = NOW.date() + timedelta(days=offset)
            for side in ("mid", "bid", "ask"):
                assert monthly.strip(hub, day, side=side) == full.strip(hub, day, side=side)
                end = day + timedelta(days=1)
                assert monthly.resolve(hub, day, end, side=side) == full.resolve(
                    hub, day, end, side=side
                )
                asked += 1
        for month in ("2026-11", "2026-12", "2027-01", "2027-02"):
            assert monthly.month(hub, month) == full.month(hub, month)
    assert asked and any(full.strip("TTF", NOW.date() + timedelta(days=k)) for k in range(9))
    # Each month is read once, whatever is asked of it.
    months = [first for first, _after in reads]
    assert len(months) == len(set(months))


def test_a_month_not_asked_is_not_read() -> None:
    reads: list[tuple[date, date]] = []

    def loader(first: date, after: date) -> list[PriceCandidate]:
        reads.append((first, after))
        return []

    book = _MonthlyPriceBook(now=NOW, candidates=[], loader=loader)
    book.resolve("TTF", date(2026, 12, 20), date(2026, 12, 21))
    book.resolve("TTF", date(2026, 12, 1), date(2027, 1, 1))
    assert reads == [(date(2026, 12, 1), date(2027, 1, 1))]
    # A strip of 3 Jan may start up to 30 days before it: December is held, January is read.
    book.strip("TTF", date(2027, 1, 3))
    assert reads[1:] == [(date(2027, 1, 1), date(2027, 2, 1))]


def test_no_strip_is_longer_than_the_book_looks_back_for_one() -> None:
    first = date(2026, 1, 1)
    for offset in range(400):
        start = first + timedelta(days=offset)
        for days in range(LONGEST_STRIP_DAYS + 1, LONGEST_STRIP_DAYS + 40):
            assert strip_kind(start, start + timedelta(days=days)) is None
