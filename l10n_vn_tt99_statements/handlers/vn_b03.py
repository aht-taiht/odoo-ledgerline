# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""B03-DN — Cash flow statement, direct and indirect method (BR-VN-01, BR-VN-05, BR-VN-08)."""
from odoo import models
from odoo.tools import format_amount

from . import vn_base


class LedgerlineHandlerVnB03(models.AbstractModel):
    _name = "ledgerline.handler.vn.b03"
    _inherit = "ledgerline.handler.vn.base"
    _description = "Vietnam B03-DN Handler"

    _vn_exclude_closing = True

    def _ledgerline_ignores_comparison(self):
        return True

    def _ledgerline_compute(self, report, comp):
        vn_base.add_previous_year_group(comp)
        result = super()._ledgerline_compute(report, comp)
        return vn_base.merge_text_columns(result, comp)

    def _ledgerline_control_checks(self, report, comp, lines):
        """Unclassified cash movements and 50 + 60 + 61 = 70 (BR-VN-05)."""
        warnings = []
        for group in comp.column_groups:
            data = self._vn_cash_rows(comp, group)
            if not comp.is_zero(data["unclassified"]):
                warnings.append({"type": "unclassified_cash", "level": "warning", "message": self.env._(
                    "Unclassified cash movements: %(amount)s (%(period)s). Add a rule to the cash flow mapping table "
                    "(Settings > Accounting > Ledgerline - Vietnam).",
                    amount=format_amount(self.env, data["unclassified"], comp.currency), period=group["label"])})
        by_code = {line.get("code"): line for line in lines if line.get("code")}
        prefix = "B03I_" if "B03I_50" in by_code else "B03D_"
        net, begin, fx, end = (by_code.get(prefix + code) for code in ("50", "60", "61", "70"))
        if net and begin and fx and end:
            # lines are still laid out as period x column here (the text columns are merged afterwards)
            columns = comp.compiled["columns"]
            for gi, _group in enumerate(comp.column_groups):
                for ci, column in enumerate(columns):
                    if column["figure_type"] != "monetary":
                        continue
                    index = gi * len(columns) + ci
                    gap = end["v"][index] - net["v"][index] - begin["v"][index] - fx["v"][index]
                    if not comp.is_zero(gap):
                        warnings.append({"type": "cash_control", "level": "danger", "message": self.env._(
                            "Cash at the end (70) differs from 50 + 60 + 61 by %(amount)s. "
                            "Some cash movements are not classified.",
                            amount=format_amount(self.env, gap, comp.currency))})
        if "B03I_20" in by_code:
            warnings += self._vn_check_indirect_against_direct(comp, by_code["B03I_20"])
        return warnings

    def _vn_check_indirect_against_direct(self, comp, line):
        """Net operating cash flow of the indirect method against the flows classified 01-07 (BR-VN-05)."""
        warnings = []
        columns = comp.compiled["columns"]
        for gi, group in enumerate(comp.column_groups):
            direct = sum(
                amount for code, _account, _account_id, amount in self._vn_cash_rows(comp, group)["rows"]
                if code in ("01", "02", "03", "04", "05", "06", "07"))
            for ci, column in enumerate(columns):
                if column["figure_type"] != "monetary":
                    continue
                gap = line["v"][gi * len(columns) + ci] - direct
                if not comp.is_zero(gap):
                    warnings.append({"type": "indirect_gap", "level": "warning", "message": self.env._(
                        "Net operating cash flow (20) of the indirect method differs from the direct method by "
                        "%(amount)s (%(period)s).",
                        amount=format_amount(self.env, gap, comp.currency), period=group["label"])})
        return warnings

    def _vn_statutory_form(self, source):
        _ = self.env._
        indirect = bool(source.comp.report.root_report_id)
        return {
            "title": _("CASH FLOW STATEMENT"),
            "subtitle": _("(Indirect method)") if indirect else _("(Direct method)"),
            "number": _("Form No. B 03 - DN"),
            "legal": _("(Issued under Circular No. 99/2025/TT-BTC dated 27/10/2025 of the Ministry of Finance)"),
            "short_name": "B03-DN",
            "period": "range",
        }

    def _vn_statutory_table(self, source, form):
        return self._vn_two_period_table(source, form)
