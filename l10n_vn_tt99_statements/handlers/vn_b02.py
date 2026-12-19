# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""B02-DN — Income statement (BR-VN-01, BR-VN-06, BR-VN-09)."""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL, format_amount

from . import vn_base


class LedgerlineHandlerVnB02(models.AbstractModel):
    _name = "ledgerline.handler.vn.b02"
    _inherit = "ledgerline.handler.vn.base"
    _description = "Vietnam B02-DN Handler"

    _vn_exclude_closing = True

    def _ledgerline_ignores_comparison(self):
        return True

    def _ledgerline_compute(self, report, comp):
        vn_base.add_previous_year_group(comp)
        result = super()._ledgerline_compute(report, comp)
        return vn_base.merge_text_columns(result, comp)

    def _ledgerline_control_checks(self, report, comp, lines):
        warnings = self._vn_check_unmapped_results(comp) + self._vn_check_closing_transfer(comp, lines)
        if not comp.company.ledgerline_vn_borrowing_tag_id:
            warnings.append({"type": "borrowing_costs", "level": "warning", "message": self.env._(
                "Code 24 'Of which: borrowing costs' is 0: set the Borrowing cost accounts tag in Settings > Accounting > "
                "Ledgerline - Vietnam.")})
        return warnings

    def _vn_check_unmapped_results(self, comp):
        """Accounts of classes 5 to 8 with a result in the period that no line of the statement reads (F-05).

        Costs left on 621-627 instead of being closed to 154/632 are the usual case: the profit would be wrong
        without any sign. The closing account 911 is not part of the statement.
        """
        interval = comp.interval("strict_range", comp.column_groups[0])
        scan = self._vn_scan(comp, [interval])
        terms = self._vn_report_terms(comp)
        codes = self._vn_codes(comp)
        found = []
        for account_id in scan["by_account"]:
            code = codes.get(account_id, "")
            if not code or code[0] not in "5678" or code.startswith(vn_base.CLOSING_PREFIX):
                continue
            if comp.is_zero(self._vn_account_totals(scan, account_id, interval)[0]):
                continue
            if not any(term.matches(code) for term in terms):
                found.append(code)
        if not found:
            return []
        found.sort()
        shown = ", ".join(found[:10]) + (" …" if len(found) > 10 else "")
        return [{"type": "unmapped_accounts", "level": "warning", "message": self.env._(
            "%(count)s accounts with a result in this period are not in any line of this statement: %(accounts)s.",
            count=len(found), accounts=shown)}]

    def _vn_check_closing_transfer(self, comp, lines):
        """Code 60 equals what the closing entries of the year moved to 421 (F-05).

        B02 leaves the closing entries out (BR-VN-06), so the figure is computed from the accounts of classes 5 to 8;
        the closing entries are the books' own account of the same profit. They differ when an account was left
        out of the closing or the closing is wrong. Dividends debit 421 without touching 911: not a difference.
        Only a whole fiscal year can be compared, as the closing carries the profit of the whole year.
        """
        group = comp.column_groups[0]
        date_from, date_to = group["date_from"], group["date_to"]
        if comp.fiscal_year(date_to)[0] != date_from:
            return []
        closing_ids = sorted(self._vn_account_ids(comp, (vn_base.CLOSING_PREFIX,)))
        profit_ids = sorted(self._vn_account_ids(comp, ("421",)))
        if not closing_ids or not profit_ids:
            return []
        # not comp.base_domain(): it leaves the closing entries out, which are exactly what is read here
        base = (Domain("company_id", "in", list(comp.options.company_ids))
                & Domain("parent_state", "in", ["posted", "draft"] if comp.options.include_draft else ["posted"])
                & Domain("display_type", "not in", ("line_section", "line_subsection", "line_note"))
                & Domain("date", ">=", date_from) & Domain("date", "<=", date_to))
        query = comp.aml_query(base & Domain("account_id", "in", closing_ids))
        query.groupby = SQL("1")
        closing_moves = [row[0] for row in self.env.execute_query(
            query.select(SQL.identifier(query.table._alias, "move_id")))]
        if not closing_moves:
            return []  # the year is not closed
        query = comp.aml_query(base & Domain("account_id", "in", profit_ids) & Domain("move_id", "in", closing_moves))
        [(balance,)] = self.env.execute_query(query.select(
            SQL("COALESCE(SUM(%s), 0)", SQL.identifier(query.table._alias, "balance"))))
        transferred = comp.round(-balance)
        line = next((l for l in lines if l.get("code") == "B02_60"), None)
        columns = comp.compiled["columns"]
        index = next((i for i, column in enumerate(columns) if column["expression_label"] == "balance"), None)
        if line is None or index is None or not isinstance(line["v"][index], (int, float)):
            return []
        profit = line["v"][index]
        if comp.is_zero(transferred - profit):
            return []
        return [{"type": "closing_transfer", "level": "warning", "message": self.env._(
            "The closing entries of the year moved %(transferred)s to account 421, but code 60 of this statement is "
            "%(profit)s. Check that every account of classes 5 to 8 was closed to 911 and that the closing entries "
            "are right.",
            transferred=format_amount(self.env, transferred, comp.currency),
            profit=format_amount(self.env, profit, comp.currency))}]

    def _vn_statutory_form(self, source):
        _ = self.env._
        return {
            "title": _("INCOME STATEMENT"),
            "number": _("Form No. B 02 - DN"),
            "legal": _("(Issued under Circular No. 99/2025/TT-BTC dated 27/10/2025 of the Ministry of Finance)"),
            "short_name": "B02-DN",
            "period": "range",
            "note": _("Items marked (*) are only reported by joint stock companies."),
        }

    def _vn_statutory_table(self, source, form):
        return self._vn_two_period_table(source, form)
