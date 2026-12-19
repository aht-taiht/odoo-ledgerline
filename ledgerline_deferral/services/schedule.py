# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Deferral schedule (`05` §17.3).

Pure Python: no ORM import, so the rules can be tested on their own.  The
caller passes the company currency rounding function (``res.currency.round``)
and the fiscal year end, keeping this module independent from Odoo models.
"""
from __future__ import annotations

import calendar
import datetime

from dateutil.relativedelta import relativedelta

ONE_DAY = datetime.timedelta(days=1)
METHODS = ("day", "month", "full_months")
PERIODICITIES = ("month", "quarter", "year")


def _month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _fiscal_bounds(day, fiscal_year_last):
    """Start and end of the fiscal year containing ``day``.

    ``fiscal_year_last`` is ``(month, day)``, as stored on ``res.company``.
    """
    month, last_day = fiscal_year_last

    def end_for(year):
        return datetime.date(year, month, min(last_day, calendar.monthrange(year, month)[1]))

    end = end_for(day.year)
    if day > end:
        end = end_for(day.year + 1)
    start = datetime.date(end.year - 1, end.month, min(last_day, calendar.monthrange(end.year - 1, end.month)[1])) + ONE_DAY
    return start, end


def iter_periods(start, end, periodicity, fiscal_year_last):
    """Yield ``(period_start, period_end)`` covering ``[start, end]``."""
    if periodicity not in PERIODICITIES:
        periodicity = "month"
    if periodicity == "month":
        current = start.replace(day=1)
        while current <= end:
            period_end = _month_end(current)
            yield current, period_end
            current = period_end + ONE_DAY
        return
    anchor = _fiscal_bounds(start, fiscal_year_last)[0]
    step = relativedelta(months=3) if periodicity == "quarter" else relativedelta(years=1)
    while anchor <= end:
        period_end = anchor + step - ONE_DAY
        yield anchor, period_end
        anchor = period_end + ONE_DAY


def _weight(period_start, period_end, start, end, method):
    low = max(period_start, start)
    high = min(period_end, end)
    if low > high:
        return 0.0
    if method == "day":
        return float((high - low).days + 1)
    weight = 0.0
    current = low.replace(day=1)
    while current <= high:
        month_end = _month_end(current)
        segment_start = max(current, low)
        segment_end = min(month_end, high)
        days = (segment_end - segment_start).days + 1
        if method == "full_months":
            weight += 1.0
        else:  # month: full months count 1, partial months proportionally
            weight += days / month_end.day
        current = month_end + ONE_DAY
    return weight


def _round(value, rounding):
    if callable(rounding):
        return rounding(value)
    if isinstance(rounding, (int, float)) and rounding:
        return round(value / rounding) * rounding
    return round(value, 2)


def compute_schedule(amount, start, end, method="month", periodicity="month",
                     fiscal_year_last=(12, 31), rounding=None):
    """Split ``amount`` over the periods of ``[start, end]`` (BR-DF-03/04).

    :return: ``[(period_end_date, amount_i), ...]``; the last amount absorbs
        the rounding, so the parts always add up to ``amount`` exactly.
    """
    if not start or not end or end < start:
        return []
    if method not in METHODS:
        method = "month"
    parts = []
    for period_start, period_end in iter_periods(start, end, periodicity, fiscal_year_last):
        weight = _weight(period_start, period_end, start, end, method)
        if weight > 0:
            parts.append((period_end, weight))
    if not parts:
        return []
    total_weight = sum(weight for _date, weight in parts)
    if not total_weight:
        return []
    result = []
    allocated = 0.0
    for date, weight in parts[:-1]:
        value = _round(amount * weight / total_weight, rounding)
        result.append((date, value))
        allocated += value
    last_date, _last_weight = parts[-1]
    result.append((last_date, amount - allocated))
    return result
