# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Partner Ledger (BR-PT-01..03, `05` §3.1.11).

Receivable and/or payable accounts (``filter_account_type``); one group line per
partner ("Unknown Partner" for lines without partner) with the opening balance
``to_beginning_of_period``; journal items by keyset pages.
"""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

ACCOUNT_TYPES = {
    "receivable": ["asset_receivable"],
    "payable": ["liability_payable"],
    "both": ["asset_receivable", "liability_payable"],
}


class LedgerlineHandlerPartnerLedger(models.AbstractModel):
    _name = "ledgerline.handler.partner.ledger"
    _inherit = "ledgerline.handler.ledger"
    _description = "Partner Ledger Handler"

    _ll_group_field = "partner_id"
    _ll_prefix = "H:pl/partner_id:"
    _ll_total_id = "H:pl/total"
    _ll_kind = "partner"

    def _ll_columns(self, comp):
        _ = self.env._
        return [
            ("journal", _("Journal"), "string", True),
            ("account", _("Account"), "string", True),
            ("date", _("Date"), "date", True),
            ("date_maturity", _("Due Date"), "date", True),
            ("matching", _("Matching"), "string", True),
            ("debit", _("Debit"), "monetary", False),
            ("credit", _("Credit"), "monetary", False),
            ("amount_currency", _("Amount Currency"), "monetary", True),
            ("balance", _("Balance"), "monetary", False),
        ]

    def _ll_scope_domain(self, comp):
        # the base domain already applies account_type when the option is set;
        # without it (filter disabled) the report still covers both types
        if comp.options.account_type:
            return None
        return Domain("account_id.account_type", "in", ACCOUNT_TYPES["both"])

    def _ll_group_names(self, comp, keys):
        partners = self.env["res.partner"].with_context(active_test=False).sudo().browse(  # sudo: names only
            [k for k in keys if k])
        names = {p.id: ((p.display_name or "").lower(), p.display_name or "") for p in partners}
        names[False] = ("￿", self.env._("Unknown Partner"))
        return names

    def _ll_detail_select(self, comp, query):
        alias = query.table._alias
        journal_alias = "ledgerline_journal"
        query.add_join(
            "LEFT JOIN", journal_alias, SQL.identifier("account_journal"),
            SQL("%s = %s", SQL.identifier(journal_alias, "id"), SQL.identifier(alias, "journal_id")),
        )
        account_table = self.env["account.account"]._table
        account_alias = "ledgerline_account"
        query.add_join(
            "LEFT JOIN", account_alias, SQL.identifier(account_table),
            SQL("%s = %s", SQL.identifier(account_alias, "id"), SQL.identifier(alias, "account_id")),
        )
        code_sql = SQL("%s->>%s", SQL.identifier(account_alias, "code_store"), str(comp.company.root_id.id))
        return [
            ("journal_code", SQL.identifier(journal_alias, "code")),
            ("account_code", code_sql),
            ("date_maturity", SQL.identifier(alias, "date_maturity")),
            ("matching_number", SQL.identifier(alias, "matching_number")),
        ]

    def _ll_detail_values(self, comp, row):
        return [
            row["journal_code"] or "",
            row["account_code"] or "",
            row["_k_date"].isoformat(),
            row["date_maturity"].isoformat() if row["date_maturity"] else None,
            row["matching_number"] or "",
            row["debit"],
            row["credit"],
            row["amount_currency"] if row["_foreign"] else None,
            None,
        ]

    def _ledgerline_line_actions(self, report, comp, line):
        if not line.get("value"):
            return []
        return [{"key": "open_partner", "label": self.env._("Open partner")}]

    def _ledgerline_line_action_open_partner(self, report, comp, line_id):
        partner_id = self._ll_group_value(line_id)
        return {
            "type": "ir.actions.act_window",
            "res_model": "res.partner",
            "res_id": partner_id,
            "views": [(False, "form")],
            "target": "current",
        }
