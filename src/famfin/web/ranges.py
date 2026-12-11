from __future__ import annotations

import calendar
import enum
from datetime import date

JANUARY = 1
MONTHS_PER_YEAR = 12


class SeriesRange(enum.StrEnum):
    ONE_MONTH = "1M"
    THREE_MONTHS = "3M"
    YEAR_TO_DATE = "YTD"
    ALL = "All"


DEFAULT_RANGE = SeriesRange.THREE_MONTHS
_MONTHS_BACK = {SeriesRange.ONE_MONTH: 1, SeriesRange.THREE_MONTHS: 3}


def months_before(day: date, months: int) -> date:
    index = day.year * MONTHS_PER_YEAR + (day.month - 1) - months
    year, month = divmod(index, MONTHS_PER_YEAR)
    last_day = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last_day))


def range_start(selected: SeriesRange, today: date) -> date | None:
    if selected is SeriesRange.ALL:
        return None
    if selected is SeriesRange.YEAR_TO_DATE:
        return date(today.year, JANUARY, 1)
    return months_before(today, _MONTHS_BACK[selected])
