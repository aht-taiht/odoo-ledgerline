# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""General Ledger (BR-GL-01..04, `05` §3.1.11).

One group line per account from one scan: segments ``< FY(df)``,
``[FY(df), df)``, ``[df, dt]`` give the opening balance (balance-sheet accounts
carry everything before ``df``; income/expense and current-year-earnings
accounts only ``[FY(df), df)``) and the period movements.
"""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

from ..engine import dates
from .ledger_base import PARTNER_ALIAS, carries_balance

LINE_PREFIX = "H:gl/account_id:"


class LedgerlineHandlerGeneralLedger(models.AbstractModel):
    _name = "ledgerline.handler.general.ledger"
    _inherit = "ledgerline.handler.ledger"
    _description = "General Ledger Handler"

    _ll_group_field = "account_id"
    _ll_prefix = LINE_PREFIX
    _ll_total_id = "H:gl/total"
    _ll_kind = "account"

    def _ll_columns(self, comp):
        _ = self.env._
        return [
            ("date", _("Date"), "date", True),
            ("communication", _("Communication"), "string", True),
            ("partner", _("Partner"), "string", True),
            ("amount_currency", _("Currency"), "monetary", True),
            ("debit", _("Debit"), "monetary", False),
            ("credit", _("Credit"), "monetary", False),
            ("balance", _("Balance"), "monetary", False),
        ]

    def _ll_opening_intervals(self, comp, account_type):
        df = comp.options.date_from
        fy_start = comp.fiscal_year(df)[0]
        if carries_balance(account_type):
            return [(None, fy_start - dates.ONE_DAY), (fy_start, df - dates.ONE_DAY)]
        return [(fy_start, df - dates.ONE_DAY)]

    def _ll_opening_lower_bound(self, comp, value):
        account = self.env["account.account"].sudo().browse(value)  # sudo: account type only
        if carries_balance(account.account_type):
            return Domain.TRUE
        return Domain("date", ">=", comp.fiscal_year(comp.options.date_from)[0])

    def _ll_group_names(self, comp, keys):
        accounts = self.env["account.account"].with_company(comp.company).with_context(active_test=False)
        # The figures are already filtered by the access rules; only the labels are read.
        return {acc.id: (acc.code or "", f"{acc.code or ''} {acc.name or ''}".strip())
                for acc in accounts.sudo().browse([k for k in keys if k])}  # sudo: names/codes only

    def _ll_detail_select(self, comp, query):
        self._ll_partner_join(query)
        col = lambda name: SQL.identifier(query.table._alias, name)  # noqa: E731
        return [
            ("label", SQL("COALESCE(NULLIF(%s, ''), %s)", col("name"), col("ref"))),
            ("partner_name", SQL.identifier(PARTNER_ALIAS, "name")),
        ]

    def _ll_detail_values(self, comp, row):
        return [
            row["_k_date"].isoformat(),
            row["label"] or "",
            row["partner_name"] or "",
            row["amount_currency"] if row["_foreign"] else None,
            row["debit"],
            row["credit"],
            None,  # running balance: filled by the client from "rb"
        ]

    def _ledgerline_line_actions(self, report, comp, line):
        return [{"key": "journal_items", "label": self.env._("Journal Items")}]

    def _ledgerline_line_action_journal_items(self, report, comp, line_id):
        return self._ledgerline_audit_domain(report, comp, line_id, {"label": "balance", "group": comp.column_groups[0]})

    # kept for backward compatibility of callers/tests
    def _ledgerline_account_from_line(self, line_id):
        value = self._ll_group_value(line_id)
        return value or None
