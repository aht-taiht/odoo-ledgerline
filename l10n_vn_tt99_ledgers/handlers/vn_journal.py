# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""S03a general journal: every journal item of the period in order of posting (one book per company)."""
from odoo import models
from odoo.tools import SQL

from . import vn_lines


class LedgerlineHandlerVnS03a(models.AbstractModel):
    _name = "ledgerline.handler.vn.s03a"
    _inherit = ["ledgerline.handler.ledger", "ledgerline.handler.vn.base"]
    _description = "Vietnam S03a General Journal Handler"
    _ll_group_field = "company_id"
    _ll_prefix = "H:vn_s03a/company_id:"
    _ll_total_id = "H:vn_s03a/total"
    _ll_kind = "company"
    _ll_has_opening = False

    def _ll_columns(self, comp):
        _ = self.env._
        return [
            ("date", _("Posting date"), "date", True),
            ("voucher", _("Voucher"), "string", True),
            ("label", _("Description"), "string", True),
            ("account", _("Account"), "string", True),
            ("counterpart", _("Counterpart account"), "string", True),
            ("debit", _("Debit"), "monetary", False),
            ("credit", _("Credit"), "monetary", False),
            ("balance", _("Debit - Credit"), "monetary", False),
        ]

    def _ll_opening_intervals(self, comp, account_type):
        return []

    def _ll_group_names(self, comp, keys):
        companies = self.env["res.company"].sudo().browse([k for k in keys if k])  # sudo: names only
        return {c.id: ((c.name or "").lower(), c.name or "") for c in companies}

    def _ll_detail_select(self, comp, query):
        alias = query.table._alias
        account_alias = "vn_account"
        query.add_join("LEFT JOIN", account_alias, SQL.identifier("account_account"), SQL(
            "%s = %s", SQL.identifier(account_alias, "id"), SQL.identifier(alias, "account_id")))
        return [
            ("account_code", SQL("%s->>%s", SQL.identifier(account_alias, "code_store"), str(comp.company.root_id.id))),
            ("label", SQL("COALESCE(NULLIF(%s, ''), %s)", SQL.identifier(alias, "name"), SQL.identifier(alias, "ref"))),
            ("counterpart", SQL.identifier(alias, "counterpart_codes")),
        ]

    def _ll_detail_values(self, comp, row):
        return [row["_k_date"].isoformat(), row["_k_name"], row["label"] or "", row["account_code"] or "",
                row["counterpart"] or "", row["debit"], row["credit"], None]

    def _ledgerline_detail_query(self, report, comp, line_id):
        spec = super()._ledgerline_detail_query(report, comp, line_id)
        if spec:
            spec["running_balance"] = False     # the difference of a journal is zero at the end of every entry
        return spec


    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("GENERAL JOURNAL"), "S03a-DN", landscape=True)
