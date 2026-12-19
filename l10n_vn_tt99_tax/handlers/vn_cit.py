# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Corporate income tax: the rate from the revenue of the previous calendar year."""
import datetime

from odoo import models
from odoo.addons.l10n_vn_tt99_statements.handlers import vn_notation as notation

# Law 67/2025/QH15, article 10 (from the 2025 tax period): the rate by the total revenue of the previous year.
CIT_RATE_BANDS = (
    (3_000_000_000, 0.15),
    (50_000_000_000, 0.17),
)
CIT_STANDARD_RATE = 0.20
# 511, 515, 711 net of the deductions of 521 (a debit balance): income is the credit side, so the sum is negated
CIT_REVENUE = "-S(511,515,711)-S(521)"


def rate_for(revenue):
    for ceiling, rate in CIT_RATE_BANDS:
        if revenue <= ceiling:
            return rate
    return CIT_STANDARD_RATE


class LedgerlineHandlerVnCit(models.AbstractModel):
    _name = "ledgerline.handler.vn.cit"
    _inherit = "ledgerline.handler.vn.base"
    _description = "Vietnam Corporate Income Tax Handler"

    def _ledgerline_custom_engines(self):
        engines = super()._ledgerline_custom_engines()
        engines["vn_cit_rate"] = self._vn_engine_cit_rate
        return engines

    def _vn_engine_cit_rate(self, comp, expr):
        """Rate of the tax period of each column group: by the revenue of the calendar year before its start, closing
        entries left out (the closing entry of 511 would cancel the revenue of a closed year)."""
        if comp.company.ledgerline_vn_cit_rate_mode == "fixed":
            return {group["key"]: comp.company.ledgerline_vn_cit_rate / 100 for group in comp.column_groups}
        terms = notation.parse_terms(CIT_REVENUE)
        rates = {}
        for group in comp.column_groups:
            year = group["date_from"].year - 1
            interval = (datetime.date(year, 1, 1), datetime.date(year, 12, 31))
            scan = self._vn_scan(comp, [interval], result=True)
            rates[group["key"]] = rate_for(self._vn_evaluate(comp, scan, terms, interval))
        return rates

    def _vn_statutory_form(self, source):
        _ = self.env._
        final = source.comp.report == self.env.ref("l10n_vn_tt99_tax.vn_tax_cit_final", raise_if_not_found=False)
        return {
            "title": _("CORPORATE INCOME TAX FINALIZATION") if final else _("PROVISIONAL CORPORATE INCOME TAX"),
            "number": "",
            "legal": _("(Issued under Circular No. 99/2025/TT-BTC dated 27/10/2025 of the Ministry of Finance)"),
            "short_name": "CIT-DN",
            "period": "range",
        }

    def _vn_statutory_table(self, source, form):
        return self._vn_two_period_table(source, form)

    def _vn_table_rows(self, source):
        """The rate is a percentage: the print shows 15,0%, not the 0 that a figure of dong would round to."""
        rows = []
        for r in source.iter_rows():
            cells = [self._vn_cell(source, v, c) for v, c in zip(r["values"], source.columns, strict=False)]
            if r["group"].get("code") == "CIT_15":
                cells = [f"{v * 100:.1f}%".replace(".", ",") if isinstance(v, int | float) and c["figure_type"] == "monetary"
                         else cell for cell, v, c in zip(cells, r["values"], source.columns, strict=False)]
            rows.append({"name": r["name"], "depth": r["depth"],
                         "bold": r["kind"] in ("total", "group") or (r["group"].get("hl") or 9) <= 3, "cells": cells})
        return rows
