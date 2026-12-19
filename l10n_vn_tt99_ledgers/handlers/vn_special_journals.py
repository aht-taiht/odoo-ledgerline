# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""S03a1 to S03a4, the special journals: one row per entry that has an anchor account (cash and bank, receivables,
payables) on one side, with the amounts of the counterpart accounts in one column per account group.

Rows are read from the counterpart pairs of posted entries, so a debit of 330 against a credit of 300 on revenue and 30
on tax is one row with 330 in the money column, 300 under revenue and 30 under tax.
"""
from odoo import models
from odoo.tools import SQL

from . import vn_lines

LABELS = {   # group code of the counterpart account -> (column key, English label)
    "REV": ("rev", "Revenue"), "AR": ("ar", "Receivables"), "AP": ("ap", "Payables"), "EXP": ("exp", "Expenses"),
    "TAX": ("tax", "Tax"), "INV": ("inv", "Inventory"),
}


class LedgerlineHandlerVnSpecial(models.AbstractModel):
    _name = "ledgerline.handler.vn.special"
    _inherit = ["ledgerline.handler.ledger", "ledgerline.handler.vn.base"]
    _description = "Vietnam Special Journal Handler (base)"
    _ll_group_field = "company_id"
    _ll_kind = "company"
    _ll_has_opening = False

    # Journals override ------------------------------------------------------
    _vn_anchor_side = "debit"            # side of the anchor account in the pair
    _vn_anchor_groups = ()               # group codes of the anchor account
    _vn_groups = ("REV", "AR", "AP", "EXP", "TAX")   # counterpart groups with a column of their own

    def _ll_columns(self, comp):
        _ = self.env._
        texts = {"Revenue": _("Revenue"), "Receivables": _("Receivables"), "Payables": _("Payables"),
                 "Expenses": _("Expenses"), "Tax": _("Tax"), "Inventory": _("Inventory")}
        columns = [("date", _("Posting date"), "date", True), ("voucher", _("Voucher"), "string", True),
                   ("money", _("Amount"), "monetary", False)]
        columns += [(LABELS[code][0], texts[LABELS[code][1]], "monetary", False) for code in self._vn_groups]
        columns.append(("other", _("Other"), "monetary", False))
        return columns

    def _ledgerline_columns_spec(self, comp):
        columns = super()._ledgerline_columns_spec(comp)
        for column in columns:
            column["blank_if_zero"] = column["figure_type"] == "monetary"
            column["sortable"] = False
        return columns

    # ------------------------------------------------------------------ #
    def _vn_money_keys(self):
        return ["money"] + [LABELS[code][0] for code in self._vn_groups] + ["other"]

    def _vn_pair_selects(self):
        """SUM columns of the grouped query: the money and one per counterpart group."""
        other_side = "credit" if self._vn_anchor_side == "debit" else "debit"
        cases = [SQL("SUM(p.amount) AS money")]
        for code in self._vn_groups:
            cases.append(SQL("SUM(CASE WHEN ctag.code = %s THEN p.amount ELSE 0 END) AS %s",
                             code, SQL.identifier(LABELS[code][0])))
        cases.append(SQL("SUM(CASE WHEN ctag.code IS NULL OR ctag.code NOT IN %s THEN p.amount ELSE 0 END) AS other",
                         tuple(self._vn_groups)))
        return cases, other_side

    def _vn_from_where(self, comp, other_side):
        """FROM ... WHERE of the pairs of the book (posted entries of the selected companies in the period)."""
        pair = self.env["l10n_vn_tt99.counterpart.pair"]._table
        account = self.env["account.account"]._table
        tag = self.env["l10n_vn_tt99.account.tag"]._table
        options = comp.options
        period = [("company_id", "in", list(options.company_ids)), ("date", ">=", options.date_from),
                  ("date", "<=", options.date_to)]
        # Raw SQL skips the record rules of the reader: a pair counts only if its entry and both of its journal items
        # are readable through the ORM.
        readable_moves = self.env["account.move"]._search(period + [("state", "=", "posted")]).subselect()
        readable_lines = self.env["account.move.line"]._search(period + [("parent_state", "=", "posted")]).subselect()
        return SQL(
            "FROM %s p JOIN account_move m ON m.id = p.move_id "
            "JOIN %s anchor ON anchor.id = p.%s "
            "JOIN %s atag ON atag.id = anchor.counterpart_tag_id AND atag.code IN %s "
            "JOIN %s cp ON cp.id = p.%s LEFT JOIN %s ctag ON ctag.id = cp.counterpart_tag_id "
            "WHERE m.state = 'posted' AND m.company_id IN %s AND m.date >= %s AND m.date <= %s "
            "AND m.id IN %s AND p.debit_line_id IN %s AND p.credit_line_id IN %s",
            SQL.identifier(pair), SQL.identifier(account), SQL.identifier(f"{self._vn_anchor_side}_account_id"),
            SQL.identifier(tag), tuple(self._vn_anchor_groups), SQL.identifier(account),
            SQL.identifier(f"{other_side}_account_id"), SQL.identifier(tag),
            tuple(options.company_ids), options.date_from, options.date_to, readable_moves, readable_lines, readable_lines)

    def _ll_group_names(self, comp, keys):
        companies = self.env["res.company"].sudo().browse([k for k in keys if k])  # sudo: names only
        return {c.id: ((c.name or "").lower(), c.name or "") for c in companies}

    def _ledgerline_compute(self, report, comp):
        columns = self._ledgerline_columns_spec(comp)
        index = {c["expression_label"]: i for i, c in enumerate(columns)}
        keys = self._vn_money_keys()
        selects, other_side = self._vn_pair_selects()
        rows = self.env.execute_query_dict(SQL(
            "SELECT m.company_id AS company_id, COUNT(DISTINCT m.id) AS count, %s %s GROUP BY m.company_id",
            SQL(", ").join(selects), self._vn_from_where(comp, other_side)))
        names = self._ll_group_names(comp, [r["company_id"] for r in rows])
        lines, sums = [], dict.fromkeys(keys, 0.0)
        for row in sorted(rows, key=lambda r: names.get(r["company_id"], ("",))):
            values = [None] * len(columns)
            for key in keys:
                values[index[key]] = row[key] or 0.0
                sums[key] += row[key] or 0.0
            name = names.get(row["company_id"], ("", ""))
            lines.append(vn_lines.group_line(
                self.env, comp, self._ll_line_id(row["company_id"]), name=name[1], code=name[0], kind="company",
                values=values, count=row["count"]))
        total = [None] * len(columns)
        for key, amount in sums.items():
            total[index[key]] = amount
        lines.append(vn_lines.total_line(self.env, self._ll_total_id, total))
        return {"columns": columns, "lines": lines, "warnings": []}

    def _ledgerline_detail_rows(self, report, comp, line_id, key, direction, limit):
        company_id = self._ll_group_value(line_id)
        if company_id is None:
            return None
        selects, other_side = self._vn_pair_selects()
        grouped = SQL(
            "SELECT m.date AS _k_date, COALESCE(m.name, '') AS _k_name, m.id AS _k_id, m.id AS move_id, %s %s "
            "AND m.company_id = %s GROUP BY m.id, m.date, m.name",
            SQL(", ").join(selects), self._vn_from_where(comp, other_side), company_id)
        backwards = direction in ("prev", "last")
        condition = SQL("")
        if key is not None and direction in ("next", "prev"):
            condition = SQL("WHERE (_k_date, _k_name, _k_id) %s (%s, %s, %s)", SQL("<" if backwards else ">"), *key)
        order = SQL("DESC") if backwards else SQL("ASC")
        rows = self.env.execute_query_dict(SQL(
            "SELECT * FROM (%s) journal %s ORDER BY _k_date %s, _k_name %s, _k_id %s LIMIT %s",
            grouped, condition, order, order, order, limit + 1))
        has_more = len(rows) > limit
        rows = rows[:limit]
        if backwards:
            rows.reverse()
        keys = self._vn_money_keys()
        for row in rows:
            row["balance"] = row["money"] or 0.0
            row["id"] = f"{line_id}/move:{row['move_id']}"
            row["v"] = [row["_k_date"].isoformat(), row["_k_name"]] + [row[k] or 0.0 for k in keys]
            row["m"] = {"move_id": row["move_id"], "move_name": row["_k_name"], "partner_id": False, "currency_id": None,
                        "aml_id": None}
        return rows, has_more

    def _ledgerline_first_pages(self, report, comp, groups, limit):
        return vn_lines.first_pages(self, report, comp, groups, limit)

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        return None


class LedgerlineHandlerVnS03a1(models.AbstractModel):
    _name = "ledgerline.handler.vn.s03a1"
    _inherit = "ledgerline.handler.vn.special"
    _description = "Vietnam S03a1 Cash Receipts Journal Handler"
    _ll_prefix = "H:vn_s03a1/company_id:"
    _ll_total_id = "H:vn_s03a1/total"
    _vn_anchor_side = "debit"
    _vn_anchor_groups = ("CASH", "BANK")

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("CASH RECEIPTS JOURNAL"), "S03a1-DN", landscape=True)


class LedgerlineHandlerVnS03a2(models.AbstractModel):
    _name = "ledgerline.handler.vn.s03a2"
    _inherit = "ledgerline.handler.vn.special"
    _description = "Vietnam S03a2 Cash Disbursements Journal Handler"
    _ll_prefix = "H:vn_s03a2/company_id:"
    _ll_total_id = "H:vn_s03a2/total"
    _vn_anchor_side = "credit"
    _vn_anchor_groups = ("CASH", "BANK")

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("CASH DISBURSEMENTS JOURNAL"), "S03a2-DN", landscape=True)


class LedgerlineHandlerVnS03a3(models.AbstractModel):
    _name = "ledgerline.handler.vn.s03a3"
    _inherit = "ledgerline.handler.vn.special"
    _description = "Vietnam S03a3 Purchases Journal Handler"
    _ll_prefix = "H:vn_s03a3/company_id:"
    _ll_total_id = "H:vn_s03a3/total"
    _vn_anchor_side = "credit"
    _vn_anchor_groups = ("AP",)
    _vn_groups = ("INV", "EXP", "TAX")

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("PURCHASES JOURNAL"), "S03a3-DN")


class LedgerlineHandlerVnS03a4(models.AbstractModel):
    _name = "ledgerline.handler.vn.s03a4"
    _inherit = "ledgerline.handler.vn.special"
    _description = "Vietnam S03a4 Sales Journal Handler"
    _ll_prefix = "H:vn_s03a4/company_id:"
    _ll_total_id = "H:vn_s03a4/total"
    _vn_anchor_side = "debit"
    _vn_anchor_groups = ("AR",)
    _vn_groups = ("REV", "TAX")


    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("SALES JOURNAL"), "S03a4-DN")
