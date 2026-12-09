"""UK Bank Holidays & European Gas Exchange Holiday Calendars (ICE Endex / EEX / TARGET2).

Algorithmic, deterministic calendar covering:
- **UK / NBP (ICE Endex UK / England & Wales Bank Holidays)**: New Year's Day (with
  Monday substitute), Good Friday, Easter Monday, Early May Bank Holiday, Spring Bank
  Holiday (last Monday of May), Summer Bank Holiday (last Monday of August), Christmas
  Day and Boxing Day (with Monday/Tuesday substitutes).
- **EU / TTF / THE / PEG / ZTP / PSV (ICE Endex / EEX / TARGET2)**: New Year's Day,
  Good Friday, Easter Monday, Labour Day (1 May), Christmas Day, Boxing Day (26 Dec).

Used by :mod:`eurogas_nexus.domain.market.products` to compute accurate ``DA`` next
working day and 3-day / 4-day holiday-extended ``WE`` weekend contracts (e.g., Good
Friday through Easter Monday = 4 gas days).

Pure domain module: no database, no network, no clock.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm (Meeus/Jones/Butcher) for Western Easter Sunday."""

    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l_val = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_val) // 451
    month = (h + l_val - 7 * m + 114) // 31
    day = ((h + l_val - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _substitute_monday(day: date) -> date:
    """England & Wales substitute rule: Saturday -> Monday, Sunday -> Monday."""

    if day.weekday() == 5:
        return day + timedelta(days=2)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _first_monday(year: int, month: int) -> date:
    d = date(year, month, 1)
    offset = (0 - d.weekday()) % 7
    return d + timedelta(days=offset)


def _last_monday(year: int, month: int) -> date:
    if month == 12:
        d = date(year, 12, 31)
    else:
        d = date(year, month + 1, 1) - timedelta(days=1)
    offset = (d.weekday() - 0) % 7
    return d - timedelta(days=offset)


@lru_cache(maxsize=64)
def uk_bank_holidays(year: int) -> frozenset[date]:
    """England & Wales Bank Holidays for ``year`` (ICE Endex NBP / GB OTC calendar)."""

    easter = easter_sunday(year)
    holidays: set[date] = {
        _substitute_monday(date(year, 1, 1)),  # New Year's Day
        easter - timedelta(days=2),  # Good Friday
        easter + timedelta(days=1),  # Easter Monday
        _first_monday(year, 5),  # Early May Bank Holiday
        _last_monday(year, 5),  # Spring Bank Holiday
        _last_monday(year, 8),  # Summer Bank Holiday
    }
    xmas = date(year, 12, 25)
    boxing = date(year, 12, 26)
    if xmas.weekday() == 5:  # Sat -> Mon 27, Tue 28
        holidays.update({date(year, 12, 27), date(year, 12, 28)})
    elif xmas.weekday() == 6:  # Sun -> Mon 26 (Boxing), Tue 27 (Xmas sub)
        holidays.update({date(year, 12, 26), date(year, 12, 27)})
    elif boxing.weekday() == 5:  # Xmas Fri, Boxing Sat -> Fri 25, Mon 28
        holidays.update({xmas, date(year, 12, 28)})
    else:
        holidays.update({xmas, boxing})
    return frozenset(holidays)


@lru_cache(maxsize=64)
def eu_exchange_holidays(year: int) -> frozenset[date]:
    """Continental European gas exchange holidays (ICE Endex TTF / EEX / TARGET2)."""

    easter = easter_sunday(year)
    return frozenset(
        {
            date(year, 1, 1),  # New Year's Day
            easter - timedelta(days=2),  # Good Friday
            easter + timedelta(days=1),  # Easter Monday
            date(year, 5, 1),  # Labour Day
            date(year, 12, 25),  # Christmas Day
            date(year, 12, 26),  # Boxing Day / St. Stephen's Day
        }
    )


def exchange_holidays(market: str, years: tuple[int, ...] | list[int]) -> frozenset[date]:
    """Return combined exchange holidays for ``market`` across ``years``.

    ``market`` may be a hub (``NBP``, ``TTF``, ``THE``, ``PEG``, ``ZTP``, ``PSV``)
    or market code (``UK``, ``GB``, ``EU``, ``TARGET2``).
    """

    key = (market or "EU").strip().upper()
    is_uk = key in {"UK", "GB", "NBP", "ICE_UK", "UK_BANK"}
    fn = uk_bank_holidays if is_uk else eu_exchange_holidays
    out: set[date] = set()
    for yr in years:
        out.update(fn(int(yr)))
    return frozenset(out)


def is_working_day(day: date, market: str = "EU") -> bool:
    """Whether ``day`` is a trading working day (Mon-Fri and not an exchange holiday)."""

    if day.weekday() >= 5:
        return False
    return day not in exchange_holidays(market, (day.year,))


def weekend_block(trade_date: date, holidays: frozenset[date]) -> tuple[date, date]:
    """Return the (first_gas_day, last_gas_day) of the next Weekend (WE) block.

    Standard weekends are Saturday..Sunday (2 gas days). When Friday immediately before
    Saturday and/or Monday immediately after Sunday are exchange holidays (e.g. Easter
    4-day weekend or UK Bank Holiday 3-day weekend), the block extends to cover the
    contiguous non-working holiday days (matching ICE Endex / Trayport ``WE`` /
    Extended Weekend conventions).
    """

    saturday = trade_date + timedelta(days=(5 - trade_date.weekday()) % 7 or 7)
    first = saturday
    # Extend backward into contiguous Friday holidays only when still after trade_date.
    while (first - timedelta(days=1)) in holidays and (first - timedelta(days=1)) > trade_date:
        first -= timedelta(days=1)
    last = saturday + timedelta(days=1)
    # Extend forward into contiguous Monday/Tuesday holidays (e.g. Easter Monday, UK Bank Hol).
    while (last + timedelta(days=1)) in holidays:
        last += timedelta(days=1)
    return first, last
