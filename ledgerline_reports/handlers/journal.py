# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Journal Report (BR-JR-01..02): journal -> journal items (keyset pages), and at
the end of each journal a tax summary (Base, Tax) from one GROUP BY query."""
from collections import defaultdict

from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

from ..engine import paging


class LedgerlineHandlerJournal(models.AbstractModel):
    _name = "ledgerline.handler.journal"
    _inherit = "ledgerline.handler.ledger"
    _description = "Journal Report Handler"

    _ll_group_field = "journal_id"
    _ll_prefix = "H:jr/journal_id:"
    _ll_total_id = "H:jr/total"
    _ll_kind = "journal"
    _ll_has_opening = False

    def _ll_columns(self, comp):
        _ = self.env._
        return [
            ("date", _("Date"), "date", True),
            ("account", _("Account"), "string", True),
            ("label", _("Label"), "string", True),
            ("taxes", _("Taxes"), "string", True),
            ("debit", _("Debit"), "monetary", False),
            ("credit", _("Credit"), "monetary", False),
            ("tax_base", _("Tax base"), "monetary", False),
            ("tax_amount", _("Tax amount"), "monetary", False),
        ]

    def _ll_opening_intervals(self, comp, account_type):
        return []

    def _ll_group_names(self, comp, keys):
        journals = self.env["account.journal"].sudo().browse([k for k in keys if k])  # sudo: names and codes only
        return {j.id: (j.code or "", f"{j.name} ({j.code})") for j in journals}

    def _ll_detail_select(self, comp, query):
        alias = query.table._alias
        account_alias = "ledgerline_account"
        query.add_join(
            "LEFT JOIN", account_alias, SQL.identifier("account_account"),
            SQL("%s = %s", SQL.identifier(account_alias, "id"), SQL.identifier(alias, "account_id")),
        )
        lang = self.env.lang or "en_US"
        rel = self.env["account.move.line"]._fields["tax_ids"]
        return [
            ("account_code", SQL("%s->>%s", SQL.identifier(account_alias, "code_store"), str(comp.company.root_id.id))),
            ("label", SQL("COALESCE(NULLIF(%s, ''), %s)", SQL.identifier(alias, "name"), SQL.identifier(alias, "ref"))),
            ("tax_names", SQL(
                "(SELECT string_agg(COALESCE(t.name->>%s, t.name->>'en_US'), ', ') FROM %s r "
                "JOIN account_tax t ON t.id = r.%s WHERE r.%s = %s)",
                lang, SQL.identifier(rel.relation), SQL.identifier(rel.column2), SQL.identifier(rel.column1),
                SQL.identifier(alias, "id"))),
        ]

    def _ll_detail_values(self, comp, row):
        return [row["_k_date"].isoformat(), row["account_code"] or "", row["label"] or "", row["tax_names"] or "",
                row["debit"], row["credit"], None, None]

    def _ledgerline_detail_query(self, report, comp, line_id):
        spec = super()._ledgerline_detail_query(report, comp, line_id)
        if spec:
            spec["running_balance"] = False
        return spec

    def _ledgerline_compute(self, report, comp):
        columns = self._ledgerline_columns_spec(comp)
        width = len(columns)
        totals = self._ll_totals(comp)
        names = self._ll_group_names(comp, list(totals))
        summary = self._jr_tax_summary(comp)
        taxes = self.env["account.tax"].with_context(active_test=False).sudo().browse(  # sudo: names only
            list({t for per in summary.values() for t in per}))
        tax_names = {t.id: t.display_name for t in taxes}
        binding = comp.options.digest()
        lines = []
        sum_debit = sum_credit = 0.0
        for journal_id in sorted(totals, key=lambda j: names.get(j, ("",))):
            entry = totals[journal_id]
            if not entry["count"]:
                continue
            line_id = self._ll_line_id(journal_id)
            lines.append({
                "id": line_id, "parent": None, "name": names.get(journal_id, ("", ""))[1], "depth": 1, "hl": 1,
                "kind": "journal",
                "v": [None, None, None, None, entry["debit"], entry["credit"], None, None],
                "fl": {}, "audit": [False, False, False, False, True, True, False, False], "foldable": True,
                "group": {
                    "count": entry["count"], "initial": None,
                    "cursor_first": paging.encode_cursor(self.env, None, None, line_id, binding),
                    "cursor_last": paging.encode_cursor(self.env, None, None, line_id, binding),
                },
            })
            for tax_id, (base, tax) in sorted(summary.get(journal_id, {}).items(), key=lambda kv: tax_names.get(kv[0], "")):
                lines.append({
                    "id": f"{line_id}/tax_summary:{tax_id}", "parent": line_id,
                    "name": self.env._("Tax summary · %s", tax_names.get(tax_id, "")), "depth": 2, "hl": 3,
                    "kind": "tax_summary", "v": [None, None, None, None, None, None, base, tax],
                    "fl": {}, "audit": [False] * width, "foldable": False,
                })
            sum_debit += entry["debit"]
            sum_credit += entry["credit"]
        lines.append({
            "id": self._ll_total_id, "parent": None, "name": self.env._("Total"), "depth": 1, "hl": 0,
            "kind": "total", "v": [None, None, None, None, sum_debit, sum_credit, None, None], "fl": {},
            "audit": [False] * width, "foldable": False,
        })
        result = {"columns": columns, "lines": lines, "warnings": []}
        if comp.options.search:
            result["search"] = {"needle": comp.options.search,
                                "matched_lines": sum(t["count"] for t in totals.values()),
                                "matched_groups": len(totals)}
        return result

    def _jr_tax_summary(self, comp):
        """``{journal_id: {tax_id: (base, tax)}}`` — one UNION ALL query (BR-JR-02)."""
        domain = comp.base_domain(comp.options.date_from, comp.options.date_to)
        rel = self.env["account.move.line"]._fields["tax_ids"]
        base_query = comp.aml_query(domain)
        alias = base_query.table._alias
        base_query.add_join("JOIN", "ledgerline_tax_rel", SQL.identifier(rel.relation), SQL(
            "%s = %s", SQL.identifier("ledgerline_tax_rel", rel.column1), SQL.identifier(alias, "id")))
        base_query.groupby = SQL("1, 2")
        tax_query = comp.aml_query(domain & Domain("tax_line_id", "!=", False))
        talias = tax_query.table._alias
        tax_query.groupby = SQL("1, 2")
        sql = SQL(
            "(%s) UNION ALL (%s)",
            base_query.select(SQL.identifier(alias, "journal_id"), SQL.identifier("ledgerline_tax_rel", rel.column2),
                              SQL("SUM(%s)", SQL.identifier(alias, "balance")), SQL("0::numeric")),
            tax_query.select(SQL.identifier(talias, "journal_id"), SQL.identifier(talias, "tax_line_id"),
                             SQL("0::numeric"), SQL("SUM(%s)", SQL.identifier(talias, "balance"))),
        )
        out = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
        for journal_id, tax_id, base, tax in self.env.execute_query(sql):
            out[journal_id][tax_id][0] += base or 0.0
            out[journal_id][tax_id][1] += tax or 0.0
        return {j: {t: tuple(v) for t, v in per.items()} for j, per in out.items()}

    def _ledgerline_line_actions(self, report, comp, line):
        return []
