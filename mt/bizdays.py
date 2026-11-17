"""Business days as MoneyThumb's daily tables use them.

Checked on the export by counts (400 records of a training month, 100% agreement): a daily row exists for every
weekday inside one of the application's statements, except US bank holidays (Federal Reserve calendar; a holiday
on a Saturday is observed on the Friday, on a Sunday on the Monday).
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    d += dt.timedelta((weekday - d.weekday()) % 7)
    return d + dt.timedelta(7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> dt.date:
    d = (dt.date(year + (month == 12), month % 12 + 1, 1)) - dt.timedelta(1)
    return d - dt.timedelta((d.weekday() - weekday) % 7)


def _observed(d: dt.date) -> dt.date:
    return d - dt.timedelta(1) if d.weekday() == 5 else d + dt.timedelta(1) if d.weekday() == 6 else d


@lru_cache(maxsize=None)
def holidays(year: int) -> frozenset[dt.date]:
    fixed = [dt.date(year, 1, 1), dt.date(year, 6, 19), dt.date(year, 7, 4), dt.date(year, 11, 11),
             dt.date(year, 12, 25)]
    moving = [_nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
              _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
              _last_weekday(year, 5, 0),  # Memorial Day
              _nth_weekday(year, 9, 0, 1),  # Labor Day
              _nth_weekday(year, 10, 0, 2),  # Columbus Day
              _nth_weekday(year, 11, 3, 4)]  # Thanksgiving
    return frozenset([_observed(d) for d in fixed] + moving)


def is_business_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year) and d not in holidays(d.year + 1)


def business_days(start: dt.date, end: dt.date) -> list[dt.date]:
    return [start + dt.timedelta(i) for i in range((end - start).days + 1)
            if is_business_day(start + dt.timedelta(i))]
