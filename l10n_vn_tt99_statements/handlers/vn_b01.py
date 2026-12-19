# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""B01-DN — Statement of financial position (BR-VN-01..05, BR-VN-09)."""
from odoo import models
from odoo.addons.ledgerline_reports.engine import dates
from odoo.tools import format_amount

from . import vn_notation as notation

ANNUAL, QUARTER, HALF = "annual", "quarter", "half"
STATEMENTS = {ANNUAL: 12, QUARTER: 3, HALF: 6}      # months of the period of the statement


class LedgerlineHandlerVnB01(models.AbstractModel):
    _name = "ledgerline.handler.vn.b01"
    _inherit = "ledgerline.handler.vn.base"
    _description = "Vietnam B01-DN Handler"

    def _ledgerline_ignores_comparison(self):
        return True

    # ------------------------------------------------------------------ #
    # Option: annual or interim statement (Appendix IV of TT99, codes 420a / 420b)
    # ------------------------------------------------------------------ #
    def _ledgerline_option_specs(self, report):
        return {"statement": ANNUAL}

    def _ledgerline_clean_extra(self, report, extra):
        return {"statement": extra.get("statement") if extra.get("statement") in STATEMENTS else ANNUAL}

    def _ledgerline_option_choices(self, report):
        _ = self.env._
        return {"statement": [(ANNUAL, _("Annual statement")), (QUARTER, _("Quarterly statement")),
                              (HALF, _("Half-year statement"))]}

    # ------------------------------------------------------------------ #
    # Control lines (screen only, BR-VN-05)
    # ------------------------------------------------------------------ #
    def _ledgerline_control_checks(self, report, comp, lines):
        return self._vn_check_totals(comp, lines) + self._vn_check_unmapped(comp) + self._vn_check_retained(comp)

    def _vn_check_totals(self, comp, lines):
        by_code = {line.get("code"): line for line in lines if line.get("code")}
        assets, resources = by_code.get("B01_280"), by_code.get("B01_440")
        if not assets or not resources:
            return []
        warnings = []
        columns = comp.compiled["columns"]
        offset = 0
        for group in comp.column_groups:
            for column in columns:
                value_a, value_b = assets["v"][offset], resources["v"][offset]
                if (column["figure_type"] == "monetary" and isinstance(value_a, (int, float))
                        and isinstance(value_b, (int, float)) and not comp.is_zero(value_a - value_b)):
                    warnings.append({"type": "unbalanced", "level": "danger", "column": offset, "message": self.env._(
                        "Total assets (280) differ from total resources (440) by %(amount)s (%(column)s). "
                        "Check the accounts that are not in any line of this report.",
                        amount=format_amount(self.env, value_a - value_b, comp.currency), column=column["name"])})
                offset += 1
        return warnings

    def _vn_unmapped_accounts(self, comp):
        """Accounts with a balance at the report date that no line of the report reads."""
        date_to = comp.options.date_to
        interval = (None, date_to)
        scan = self._vn_scan(comp, [interval])
        terms = self._vn_report_terms(comp)
        codes = self._vn_codes(comp)
        found = []
        for account_id in scan["by_account"]:
            balance = self._vn_account_totals(scan, account_id, interval)[0]
            code = codes.get(account_id, "")
            if comp.is_zero(balance) or not code:
                continue
            if not any(term.matches(code) for term in terms):
                found.append(code)
        return sorted(found)

    def _vn_check_unmapped(self, comp):
        found = self._vn_unmapped_accounts(comp)
        if not found:
            return []
        shown = ", ".join(found[:10]) + (" …" if len(found) > 10 else "")
        return [{"type": "unmapped_accounts", "level": "warning", "message": self.env._(
            "%(count)s accounts with a balance are not in any line of this report: %(accounts)s.",
            count=len(found), accounts=shown)}]

    def _vn_check_retained(self, comp):
        """F-11: profit of previous years closed to 4212 and not yet moved to 4211 is shown with the current
        year (420b). Flagged when 4212 had a balance at the start of the fiscal year and 4211 has not moved since."""
        date_to = comp.options.date_to
        year_start = comp.fiscal_year(date_to)[0]
        before, this_year = (None, year_start - dates.ONE_DAY), (year_start, date_to)
        scan = self._vn_scan(comp, [before, this_year])
        carried = self._vn_evaluate(comp, scan, notation.parse_terms("S(4212)"), before)
        moved = self._vn_evaluate(comp, scan, notation.parse_terms("S(4211)"), this_year)
        if comp.is_zero(carried) or not comp.is_zero(moved):
            return []
        return [{"type": "retained_not_transferred", "level": "warning", "message": self.env._(
            "Account 4212 still holds %(amount)s of the result of previous years: move it to 4211 so that it is "
            "shown on line 420a, not with the result of the year (420b).",
            amount=format_amount(self.env, -carried, comp.currency))}]

    # ------------------------------------------------------------------ #
    # Statutory print
    # ------------------------------------------------------------------ #
    def _vn_statutory_form(self, source):
        _ = self.env._
        return {
            "title": _("STATEMENT OF FINANCIAL POSITION"),
            "number": _("Form No. B 01 - DN"),
            "legal": _("(Issued under Circular No. 99/2025/TT-BTC dated 27/10/2025 of the Ministry of Finance)"),
            "short_name": "B01-DN",
            "period": "date",
            "note": _("Items marked (*) are shown as negative figures in brackets ( )."),
        }
