# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Vietnamese books whose rows are the counterpart pairs of the journal items.

An entry is split by ``l10n_vn_tt99_counterpart`` into pairs (debit account, credit account, amount): a debit of 330 against
a credit of 300 on revenue and 30 on tax gives two pairs. A book of the debit account shows two rows, each with its own
counterpart account and amount. The totals of a group (opening balance, debit, credit) are read from the journal items in
one scan like every ledger of the engine; the rows are the pairs of those items, a page at a time (keyset on
``(date, voucher, 2 * pair + side)``).
"""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

from odoo.addons.ledgerline_reports.engine import paging

PAIR_ALIAS, COUNTERPART_ALIAS, PARTNER_ALIAS = "vn_pair", "vn_counterpart", "vn_partner"

# column key -> (default label, figure type): the books pick and relabel them
COLUMNS = {
    "date": ("Posting date", "date"),
    "voucher": ("Voucher", "string"),
    "label": ("Description", "string"),
    "partner": ("Partner", "string"),
    "counterpart": ("Counterpart account", "string"),
    "debit": ("Debit", "monetary"),
    "credit": ("Credit", "monetary"),
    "balance": ("Balance", "monetary"),
}
DETAIL_ONLY = ("date", "voucher", "label", "partner", "counterpart")


class LedgerlineHandlerVnPairs(models.AbstractModel):
    _name = "ledgerline.handler.vn.pairs"
    _inherit = "ledgerline.report.handler"
    _description = "Vietnam Ledgers read by Counterpart Pairs (mixin)"

    # Books override -------------------------------------------------------
    _vn_keys = ("date", "voucher", "label", "counterpart", "debit", "credit", "balance")
    _vn_prefixes = ()       # account code prefixes of the book; empty: every account
    _vn_labels = {}         # column key -> label of this book (English; translated in vi.po)

    # ------------------------------------------------------------------ #
    # Columns and scope
    # ------------------------------------------------------------------ #
    def _vn_label(self, key):
        # the English texts of the columns are literals of this module so that they are exported and translated
        _ = self.env._
        texts = {
            "Posting date": _("Posting date"), "Voucher": _("Voucher"), "Description": _("Description"),
            "Partner": _("Partner"), "Counterpart account": _("Counterpart account"), "Debit": _("Debit"),
            "Credit": _("Credit"), "Balance": _("Balance"), "Receipts": _("Receipts"), "Payments": _("Payments"),
            "Deposited": _("Deposited"), "Withdrawn": _("Withdrawn"), "Cash in hand": _("Cash in hand"),
            "Balance in bank": _("Balance in bank"), "Receivable balance": _("Receivable balance (debit +, credit -)"),
            "Payable balance": _("Payable balance (debit +, credit -)"),
        }
        english = self._vn_labels.get(key) or COLUMNS[key][0]
        return texts[english]

    def _ll_columns(self, comp):
        return [(key, self._vn_label(key), COLUMNS[key][1], key in DETAIL_ONLY) for key in self._vn_keys]

    def _ll_scope_domain(self, comp):
        if not self._vn_prefixes:
            return None
        return Domain("account_id", "in", sorted(self._vn_account_ids(comp, self._vn_prefixes)))

    # ------------------------------------------------------------------ #
    # Pair rows
    # ------------------------------------------------------------------ #
    def _vn_pair_union(self, comp, group_domain):
        """UNION ALL of the debit side and the credit side of the pairs of the journal items of a group."""
        domain = comp.base_domain(comp.options.date_from, comp.options.date_to) & group_domain
        scope = self._ll_scope_domain(comp)
        if scope is not None:
            domain &= scope
        pair_table = self.env["l10n_vn_tt99.counterpart.pair"]._table
        account_table = self.env["account.account"]._table
        root = str(comp.company.root_id.id)
        parts = []
        for side, own_line, other_account in ((0, "debit_line_id", "credit_account_id"),
                                              (1, "credit_line_id", "debit_account_id")):
            query = comp.aml_query(domain)
            alias = query.table._alias
            col = lambda name: SQL.identifier(alias, name)  # noqa: E731
            query.add_join("JOIN", PAIR_ALIAS, SQL.identifier(pair_table), SQL(
                "%s = %s", SQL.identifier(PAIR_ALIAS, own_line), col("id")))
            query.add_join("LEFT JOIN", COUNTERPART_ALIAS, SQL.identifier(account_table), SQL(
                "%s = %s", SQL.identifier(COUNTERPART_ALIAS, "id"), SQL.identifier(PAIR_ALIAS, other_account)))
            query.add_join("LEFT JOIN", PARTNER_ALIAS, SQL.identifier("res_partner"), SQL(
                "%s = %s", SQL.identifier(PARTNER_ALIAS, "id"), col("partner_id")))
            amount = SQL.identifier(PAIR_ALIAS, "amount")
            parts.append(query.select(
                SQL("%s AS _k_date", col("date")),
                SQL("COALESCE(%s, '') AS _k_name", col("move_name")),
                SQL("%s AS _k_id", SQL("%s * 2 + %s", SQL.identifier(PAIR_ALIAS, "id"), side)),
                SQL("%s AS move_id", col("move_id")),
                SQL("%s AS partner_id", col("partner_id")),
                SQL("%s AS aml_id", col("id")),
                SQL("COALESCE(NULLIF(%s, ''), %s) AS label", col("name"), col("ref")),
                SQL("%s AS partner_name", SQL.identifier(PARTNER_ALIAS, "name")),
                SQL("%s->>%s AS counterpart", SQL.identifier(COUNTERPART_ALIAS, "code_store"), root),
                SQL("%s AS debit", amount if side == 0 else SQL("0::numeric")),
                SQL("%s AS credit", amount if side == 1 else SQL("0::numeric")),
            ))
        return SQL("(%s) UNION ALL (%s)", *parts)

    def _vn_row_values(self, row):
        values = {
            "date": row["_k_date"].isoformat(), "voucher": row["_k_name"], "label": row["label"] or "",
            "partner": row["partner_name"] or "", "counterpart": row["counterpart"] or "",
            "debit": row["debit"], "credit": row["credit"], "balance": None,   # the client fills the running balance
        }
        return [values[key] for key in self._vn_keys]

    def _ledgerline_detail_rows(self, report, comp, line_id, key, direction, limit):
        value = self._ll_group_value(line_id)
        if value is None:
            return None
        union = self._vn_pair_union(comp, self._ll_group_domain(value))
        backwards = direction in ("prev", "last")
        condition = SQL("")
        if key is not None and direction in ("next", "prev"):
            condition = SQL("WHERE (_k_date, _k_name, _k_id) %s (%s, %s, %s)", SQL("<" if backwards else ">"), *key)
        order = SQL("DESC") if backwards else SQL("ASC")
        rows = self.env.execute_query_dict(SQL(
            "SELECT * FROM (%s) pairs %s ORDER BY _k_date %s, _k_name %s, _k_id %s LIMIT %s",
            union, condition, order, order, order, limit + 1))
        has_more = len(rows) > limit
        rows = rows[:limit]
        if backwards:
            rows.reverse()
        for row in rows:
            row["balance"] = (row["debit"] or 0.0) - (row["credit"] or 0.0)
            row["id"] = f"{line_id}/pair:{row['_k_id']}"
            row["v"] = self._vn_row_values(row)
            row["m"] = {"move_id": row["move_id"], "move_name": row["_k_name"], "partner_id": row["partner_id"],
                        "currency_id": None, "aml_id": row["aml_id"]}
        return rows, has_more

    def _ledgerline_first_pages(self, report, comp, groups, limit):
        return {
            group["line_id"]: self._ledgerline_page(report, comp, group["line_id"], group["cursor"], "first", limit)
            for group in groups
        }

    # ------------------------------------------------------------------ #
    # Control: journal items without pairs
    # ------------------------------------------------------------------ #
    def _ledgerline_compute(self, report, comp):
        result = super()._ledgerline_compute(report, comp)
        result["warnings"] = list(result.get("warnings") or []) + self._vn_check_pairs(comp)
        return result

    def _vn_check_pairs(self, comp):
        """Items of the period with no counterpart pair: their amounts are in the totals, not in the rows."""
        domain = comp.base_domain(comp.options.date_from, comp.options.date_to) & Domain("balance", "!=", 0)
        scope = self._ll_scope_domain(comp)
        if scope is not None:
            domain &= scope
        query = comp.aml_query(domain)
        alias = query.table._alias
        query.add_where(SQL(
            "NOT EXISTS (SELECT 1 FROM %s p WHERE p.debit_line_id = %s OR p.credit_line_id = %s)",
            SQL.identifier(self.env["l10n_vn_tt99.counterpart.pair"]._table),
            SQL.identifier(alias, "id"), SQL.identifier(alias, "id")))
        (count,), = self.env.execute_query(query.select(SQL("COUNT(*)")))
        if not count:
            return []
        return [{"type": "counterpart_missing", "level": "warning", "message": self.env._(
            "%(count)s journal items of this period have no counterpart pair (entries posted before the counterpart "
            "module was installed, or draft entries): they are in the totals but not in the rows. Recompute the "
            "pairs from Accounting > TT99.", count=count)}]
