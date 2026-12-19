# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Period, comparison and ``date_scope`` resolution (BR-DS-01..07).

Pure Python: no ORM access except through the ``fiscal_year`` callable given by
the caller, so the logic is unit-testable on its own.
"""
from __future__ import annotations

import datetime
from bisect import bisect_left
from dataclasses import dataclass

from dateutil.relativedelta import relativedelta

ONE_DAY = datetime.timedelta(days=1)

DATE_SCOPES = (
    "strict_range",
    "from_beginning",
    "from_fiscalyear",
    "to_beginning_of_fiscalyear",
    "to_beginning_of_period",
    "previous_return_period",
)

PERIOD_PRESETS = (
    "today",
    "this_month",
    "this_quarter",
    "this_year",
    "previous_month",
    "previous_quarter",
    "previous_year",
    "this_return_period",
    "previous_return_period",
    "custom",
)

COMPARISON_MODES = ("none", "previous", "last_year")


def month_bounds(d: datetime.date) -> tuple[datetime.date, datetime.date]:
    start = d.replace(day=1)
    return start, start + relativedelta(months=1) - ONE_DAY


def quarter_bounds(d: datetime.date) -> tuple[datetime.date, datetime.date]:
    start = datetime.date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    return start, start + relativedelta(months=3) - ONE_DAY


def is_full_month(df, dt) -> bool:
    return (df, dt) == month_bounds(df)


def is_full_quarter(df, dt) -> bool:
    return (df, dt) == quarter_bounds(df)


def preset_period(preset, today, fiscal_year, periodicity="monthly"):
    """Return ``(date_from, date_to)`` for a relative preset.

    :param fiscal_year: callable ``date -> (fy_start, fy_end)`` of the company
    :param periodicity: ``monthly`` | ``quarterly`` (tax return periodicity)
    """
    if preset == "this_return_period":
        preset = "this_quarter" if periodicity == "quarterly" else "this_month"
    elif preset == "previous_return_period":
        preset = "previous_quarter" if periodicity == "quarterly" else "previous_month"

    if preset == "today":
        return fiscal_year(today)[0], today
    if preset == "this_month":
        return month_bounds(today)
    if preset == "this_quarter":
        return quarter_bounds(today)
    if preset == "this_year":
        return fiscal_year(today)
    if preset == "previous_month":
        return month_bounds(today.replace(day=1) - ONE_DAY)
    if preset == "previous_quarter":
        return quarter_bounds(quarter_bounds(today)[0] - ONE_DAY)
    if preset == "previous_year":
        return fiscal_year(fiscal_year(today)[0] - ONE_DAY)
    raise ValueError(preset)


def previous_period(df, dt, fiscal_year, step=1):
    """The ``step``-th period before ``[df, dt]`` with the same shape.

    Full month -> month, full quarter -> quarter, full fiscal year -> fiscal year,
    otherwise the same number of days immediately before (BR-DS-06, comparison
    "Previous period").
    """
    if is_full_month(df, dt):
        return month_bounds(df - relativedelta(months=step))
    if is_full_quarter(df, dt):
        return quarter_bounds(df - relativedelta(months=3 * step))
    if (df, dt) == tuple(fiscal_year(df)):
        start = df
        for _i in range(step):
            start = fiscal_year(start - ONE_DAY)[0]
        return tuple(fiscal_year(start))
    length = (dt - df).days + 1
    new_to = df - ONE_DAY - datetime.timedelta(days=length * (step - 1))
    return new_to - datetime.timedelta(days=length - 1), new_to


def same_period_last_year(df, dt, step=1):
    new_from = df - relativedelta(years=step)
    new_to = dt - relativedelta(years=step)
    if dt == month_bounds(dt)[1]:
        # keep "end of month" semantics (e.g. Feb 29 -> Feb 28)
        new_to = month_bounds(new_to)[1]
    return new_from, new_to


def comparison_periods(df, dt, mode, count, fiscal_year, single_date=False):
    """List of ``(date_from, date_to)`` for comparison columns, newest first."""
    if mode not in ("previous", "last_year") or count < 1:
        return []
    result = []
    for step in range(1, count + 1):
        if mode == "last_year":
            p_from, p_to = same_period_last_year(df, dt, step)
        else:
            p_from, p_to = previous_period(df, dt, fiscal_year, step)
        if single_date:
            p_from = fiscal_year(p_to)[0]
        result.append((p_from, p_to))
    return result


def scope_interval(date_scope, df, dt, fiscal_year, periodicity="monthly"):
    """Interval ``(lo, hi)`` of an expression; ``lo = None`` means "from the start".

    The interval may be empty (``lo > hi``), e.g. the initial balance of an
    income account when the period starts on the first day of the fiscal year.
    """
    if date_scope == "strict_range":
        return df, dt
    if date_scope == "from_beginning":
        return None, dt
    if date_scope == "from_fiscalyear":
        return fiscal_year(dt)[0], dt
    if date_scope == "to_beginning_of_fiscalyear":
        return None, fiscal_year(df)[0] - ONE_DAY
    if date_scope == "to_beginning_of_period":
        return None, df - ONE_DAY
    if date_scope == "previous_return_period":
        if periodicity == "quarterly" and is_full_quarter(df, dt):
            return quarter_bounds(df - ONE_DAY)
        if is_full_month(df, dt):
            return month_bounds(df - ONE_DAY)
        if is_full_quarter(df, dt):
            return quarter_bounds(df - ONE_DAY)
        return previous_period(df, dt, fiscal_year)
    raise ValueError(date_scope)


@dataclass(frozen=True)
class Segments:
    """Disjoint date segments covering every interval of one computation.

    ``bounds`` is the sorted list of interval starts and ``end + 1 day``;
    PostgreSQL ``width_bucket(date, bounds)`` returns the segment index:
    segment ``s`` covers ``[bounds[s-1], bounds[s])`` with ``bounds[-1] = -inf``
    and ``bounds[len] = +inf``. Every interval is a contiguous run of segments,
    so all periods and date scopes are computed from one scan (ADR-T03).
    """

    bounds: tuple
    date_min: datetime.date | None
    date_max: datetime.date | None

    @classmethod
    def from_intervals(cls, intervals):
        intervals = [iv for iv in intervals if iv[0] is None or iv[0] <= iv[1]]
        if not intervals:
            return cls((), None, None)
        points = set()
        for lo, hi in intervals:
            if lo is not None:
                points.add(lo)
            points.add(hi + ONE_DAY)
        date_min = None if any(lo is None for lo, _hi in intervals) else min(lo for lo, _hi in intervals)
        date_max = max(hi for _lo, hi in intervals)
        return cls(tuple(sorted(points)), date_min, date_max)

    def segments(self, interval):
        """Segment indexes (``range``) making up ``interval``."""
        lo, hi = interval
        if lo is not None and lo > hi:
            return range(0)
        start = 0 if lo is None else bisect_left(self.bounds, lo) + 1
        end = bisect_left(self.bounds, hi + ONE_DAY)
        return range(start, end + 1)

    def segment_of(self, d):
        """Python mirror of ``width_bucket`` (tests and detail rows)."""
        idx = 0
        for idx_b, bound in enumerate(self.bounds):
            if d >= bound:
                idx = idx_b + 1
        return idx


def sum_segments(values_by_segment, seg_range):
    """Sum a ``{segment: number}`` mapping over a ``range`` of segments."""
    return sum(values_by_segment.get(s, 0.0) for s in seg_range)
