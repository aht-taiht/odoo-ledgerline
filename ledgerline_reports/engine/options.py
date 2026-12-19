# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Normalised report options (`05` §3.1.1 step 1, BR-OP-01..08).

``ReportOptions`` is immutable and only holds *data* options (they change the
figures, are part of the cache key and of the URL). *Display* options
(hide zero lines, rounding unit, density, folding) never reach the server
(BR-OP-04).
"""
from __future__ import annotations

import datetime
import hashlib
import json
from dataclasses import asdict, dataclass, field

from . import dates

PAYLOAD_VERSION = "2"
MAX_COMPARISON = 12
MAX_SEARCH_LENGTH = 100


@dataclass(frozen=True)
class ReportOptions:
    report_id: int
    root_report_id: int
    period_mode: str  # "range" | "single"
    preset: str  # one of dates.PERIOD_PRESETS
    date_from: datetime.date
    date_to: datetime.date
    comparison_mode: str = "none"
    comparison_count: int = 0
    journal_ids: tuple = ()
    partner_ids: tuple = ()
    account_type: str = ""  # "" | both | receivable | payable
    include_draft: bool = False
    unreconciled_only: bool = False
    hierarchy: bool = False
    company_ids: tuple = ()
    search: str = ""
    extra: tuple = field(default_factory=tuple)  # handler options ((key, value), ...)

    # ------------------------------------------------------------------ #
    def periods(self, fiscal_year):
        """Column-group periods: main period first, then comparisons (newest first)."""
        main = (self.date_from, self.date_to)
        others = dates.comparison_periods(
            self.date_from, self.date_to, self.comparison_mode, self.comparison_count,
            fiscal_year, single_date=self.period_mode == "single",
        )
        return [main, *others]

    def extra_dict(self):
        return dict(self.extra)

    def data_key(self, without_search=False):
        """Stable string of every data option (cache key, cursor binding)."""
        values = asdict(self)
        if without_search:
            values.pop("search")
        return json.dumps(values, sort_keys=True, default=str)

    def digest(self, without_search=False):
        return hashlib.sha256(self.data_key(without_search).encode()).hexdigest()[:16]

    def to_client(self):
        """JSON-friendly dict sent back to the viewer (and mirrored in the URL)."""
        return {
            "report_id": self.report_id,
            "root_report_id": self.root_report_id,
            "period": {
                "mode": self.period_mode,
                "preset": self.preset,
                "date_from": self.date_from.isoformat(),
                "date_to": self.date_to.isoformat(),
            },
            "comparison": {"mode": self.comparison_mode, "count": self.comparison_count},
            "journal_ids": list(self.journal_ids),
            "partner_ids": list(self.partner_ids),
            "account_type": self.account_type,
            "include_draft": self.include_draft,
            "unreconciled_only": self.unreconciled_only,
            "hierarchy": self.hierarchy,
            "company_ids": list(self.company_ids),
            "search": self.search,
            "extra": dict(self.extra),
        }


def to_int_tuple(values):
    """Sanitise a list of ids coming from the client/URL."""
    if not values:
        return ()
    if isinstance(values, str):
        values = values.split(",")
    result = set()
    for value in values:
        try:
            ident = int(value)
        except (TypeError, ValueError):
            continue
        if ident > 0:
            result.add(ident)
    return tuple(sorted(result))


def to_date(value):
    if isinstance(value, datetime.date):
        return value
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.date.fromisoformat(value[:10])
    except ValueError:
        return None


def to_bool(value):
    if isinstance(value, str):
        return value.lower() in ("1", "true", "yes", "on")
    return bool(value)
