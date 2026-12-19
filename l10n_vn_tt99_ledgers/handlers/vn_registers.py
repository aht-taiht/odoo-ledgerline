# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Sales register and purchase register: one row per invoice or credit note, grouped by journal.

Appendix III of TT99 has no form for them (detail books kept as management needs): they print without a number.

The row is the first payment-term item of the move, so that an invoice with several due dates is listed once; the
amounts are those of the move (``amount_*_signed``: a credit note is negative).
"""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

from . import vn_lines

MOVE_ALIAS, PARTNER_ALIAS = "vn_move", "vn_partner"


class LedgerlineHandlerVnRegister(models.AbstractModel):
    _name = "ledgerline.handler.vn.register"
    _inherit = ["ledgerline.handler.ledger", "ledgerline.handler.vn.base"]
    _description = "Vietnam Invoice Register Handler (base)"
    _ll_group_field = "journal_id"
    _ll_kind = "journal"
    _ll_has_opening = False
    _vn_move_types = ()

    def _ll_columns(self, comp):
        _ = self.env._
        return [
            ("date", _("Posting date"), "date", True),
            ("voucher", _("Voucher"), "string", True),
            ("partner", _("Partner"), "string", True),
            ("vat", _("Tax code"), "string", True),
            ("total", _("Total"), "monetary", False),
            ("tax", _("Tax"), "monetary", False),
            ("untaxed", _("Untaxed amount"), "monetary", False),
        ]

    def _ledgerline_columns_spec(self, comp):
        columns = super()._ledgerline_columns_spec(comp)
        for column in columns:
            column["blank_if_zero"] = False
        return columns

    # ------------------------------------------------------------------ #
    def _vn_register_query(self, comp, group_domain=None):
        domain = (comp.base_domain(comp.options.date_from, comp.options.date_to)
                  & Domain("display_type", "=", "payment_term")
                  & Domain("move_id.move_type", "in", list(self._vn_move_types)))
        if group_domain is not None:
            domain &= group_domain
        query = comp.aml_query(domain)
        alias = query.table._alias
        query.add_join("JOIN", MOVE_ALIAS, SQL.identifier("account_move"), SQL(
            "%s = %s", SQL.identifier(MOVE_ALIAS, "id"), SQL.identifier(alias, "move_id")))
        query.add_where(SQL(
            "NOT EXISTS (SELECT 1 FROM account_move_line e WHERE e.move_id = %s AND e.display_type = 'payment_term' "
            "AND e.id < %s)", SQL.identifier(alias, "move_id"), SQL.identifier(alias, "id")))
        return query

    def _vn_register_totals(self, comp):
        query = self._vn_register_query(comp)
        alias = query.table._alias
        query.groupby = SQL("1")
        move = lambda name: SQL.identifier(MOVE_ALIAS, name)  # noqa: E731
        rows = self.env.execute_query(query.select(
            SQL.identifier(alias, "journal_id"), SQL("COUNT(*)"), SQL("SUM(%s)", move("amount_total_signed")),
            SQL("SUM(%s)", move("amount_tax_signed")), SQL("SUM(%s)", move("amount_untaxed_signed"))))
        return {j: {"count": n, "total": total or 0.0, "tax": tax or 0.0, "untaxed": untaxed or 0.0}
                for j, n, total, tax, untaxed in rows}

    def _ll_group_names(self, comp, keys):
        journals = self.env["account.journal"].sudo().browse([k for k in keys if k])  # sudo: names and codes only
        return {j.id: (j.code or "", f"{j.name} ({j.code})") for j in journals}

    def _ledgerline_compute(self, report, comp):
        columns = self._ledgerline_columns_spec(comp)
        index = {c["expression_label"]: i for i, c in enumerate(columns)}
        totals = self._vn_register_totals(comp)
        names = self._ll_group_names(comp, list(totals))
        lines, sums = [], dict.fromkeys(("total", "tax", "untaxed"), 0.0)
        for journal_id in sorted(totals, key=lambda j: names.get(j, ("",))):
            entry = totals[journal_id]
            values = [None] * len(columns)
            for key in sums:
                values[index[key]] = entry[key]
                sums[key] += entry[key]
            lines.append(vn_lines.group_line(
                self.env, comp, self._ll_line_id(journal_id), name=names.get(journal_id, ("", ""))[1],
                code=names.get(journal_id, ("", ""))[0], kind="journal", values=values, count=entry["count"]))
        total = [None] * len(columns)
        for key, amount in sums.items():
            total[index[key]] = amount
        lines.append(vn_lines.total_line(self.env, self._ll_total_id, total))
        return {"columns": columns, "lines": lines, "warnings": []}

    def _ledgerline_detail_query(self, report, comp, line_id):
        value = self._ll_group_value(line_id)
        if value is None:
            return None
        query = self._vn_register_query(comp, self._ll_group_domain(value))
        alias = query.table._alias
        query.add_join("LEFT JOIN", PARTNER_ALIAS, SQL.identifier("res_partner"), SQL(
            "%s = %s", SQL.identifier(PARTNER_ALIAS, "id"), SQL.identifier(alias, "partner_id")))
        move = lambda name: SQL.identifier(MOVE_ALIAS, name)  # noqa: E731
        select = [
            ("move_id", SQL.identifier(alias, "move_id")),
            ("partner_id", SQL.identifier(alias, "partner_id")),
            ("balance", move("amount_total_signed")),
            ("tax", move("amount_tax_signed")),
            ("untaxed", move("amount_untaxed_signed")),
            ("partner_name", SQL.identifier(PARTNER_ALIAS, "name")),
            ("vat", SQL.identifier(PARTNER_ALIAS, "vat")),
        ]

        def to_row(row):
            return {
                "id": f"{line_id}/move:{row['move_id']}",
                "v": [row["_k_date"].isoformat(), row["_k_name"], row["partner_name"] or "", row["vat"] or "",
                      row["balance"], row["tax"], row["untaxed"]],
                "m": {"move_id": row["move_id"], "move_name": row["_k_name"], "partner_id": row["partner_id"],
                      "currency_id": None, "aml_id": row["_k_id"]},
            }

        return {"query": query, "select": select, "to_row": to_row, "running_balance": False}

    def _ledgerline_first_pages(self, report, comp, groups, limit):
        return vn_lines.first_pages(self, report, comp, groups, limit)

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        return None


class LedgerlineHandlerVnS07(models.AbstractModel):
    _name = "ledgerline.handler.vn.s07"
    _inherit = "ledgerline.handler.vn.register"
    _description = "Vietnam Sales Register Handler"
    _ll_prefix = "H:vn_s07/journal_id:"
    _ll_total_id = "H:vn_s07/total"
    _vn_move_types = ("out_invoice", "out_refund")

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("SALES REGISTER"), "SALES-REG", numbered=False)


class LedgerlineHandlerVnS08(models.AbstractModel):
    _name = "ledgerline.handler.vn.s08"
    _inherit = "ledgerline.handler.vn.register"
    _description = "Vietnam Purchase Register Handler"
    _ll_prefix = "H:vn_s08/journal_id:"
    _ll_total_id = "H:vn_s08/total"
    _vn_move_types = ("in_invoice", "in_refund")


    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("PURCHASE REGISTER"), "PURCHASE-REG", numbered=False)
