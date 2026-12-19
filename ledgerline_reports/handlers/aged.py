# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Aged Receivable / Aged Payable (BR-AG-01..05, ADR-T14).

Amount still open at the report date D = ``amount_residual`` + reconciliations
dated after D (``account_partial_reconcile.max_date > D``) — the same meaning as
Community ``residual_at_date`` — computed for every partner and age bucket in
ONE aggregate query; documents of a partner come by keyset pages.
"""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

from ..engine import paging

LATER_ALIAS = "ledgerline_later"
BASES = ("due_date", "invoice_date")


class LedgerlineHandlerAged(models.AbstractModel):
    _name = "ledgerline.handler.aged"
    _inherit = "ledgerline.report.handler"
    _description = "Aged Partner Balance Handler"

    _ag_account_type = "asset_receivable"
    _ag_sign = 1
    _ag_prefix = "H:ag/partner_id:"

    # ------------------------------------------------------------------ #
    # Options
    # ------------------------------------------------------------------ #
    def _ledgerline_search_mode(self):
        return "server"

    def _ledgerline_ignores_comparison(self):
        return True

    def _ledgerline_option_specs(self, report):
        company = self.env.company
        return {
            "aging_basis": company.ledgerline_aging_basis or "due_date",
            "aging_interval": company.ledgerline_aging_interval or 30,
        }

    def _ledgerline_option_choices(self, report):
        _ = self.env._
        return {
            "aging_basis": [("due_date", _("Due date")), ("invoice_date", _("Invoice date"))],
            "aging_interval": [(n, _("%s days", n)) for n in (7, 15, 30, 60, 90)],
        }

    def _ledgerline_clean_extra(self, report, extra):
        specs = self._ledgerline_option_specs(report)
        basis = extra.get("aging_basis")
        try:
            interval = int(extra.get("aging_interval"))
        except (TypeError, ValueError):
            interval = specs["aging_interval"]
        return {
            "aging_basis": basis if basis in BASES else specs["aging_basis"],
            "aging_interval": max(1, min(365, interval)),
        }

    def _ag_params(self, comp):
        extra = comp.options.extra_dict()
        periods = comp.company.ledgerline_aging_periods or 4
        return extra.get("aging_basis", "due_date"), int(extra.get("aging_interval", 30)), periods

    # ------------------------------------------------------------------ #
    # SQL helpers
    # ------------------------------------------------------------------ #
    def _ag_scope(self, comp):
        return (
            comp.base_domain(None, comp.options.date_to)
            & Domain("account_id.account_type", "=", self._ag_account_type)
        )

    def _ag_query(self, comp, extra_domain=None):
        domain = self._ag_scope(comp)
        if extra_domain is not None:
            domain &= extra_domain
        query = comp.aml_query(domain)
        alias = query.table._alias
        date_to = comp.options.date_to
        later = SQL(
            """(SELECT line_id, SUM(amount) AS amount FROM (
                    SELECT debit_move_id AS line_id, amount FROM account_partial_reconcile WHERE max_date > %(d)s
                    UNION ALL
                    SELECT credit_move_id, -amount FROM account_partial_reconcile WHERE max_date > %(d)s
                ) later_partials GROUP BY line_id)""",
            d=date_to,
        )
        query.add_join("LEFT JOIN", LATER_ALIAS, later,
                       SQL("%s = %s", SQL.identifier(LATER_ALIAS, "line_id"), SQL.identifier(alias, "id")))
        residual = self._ag_residual_sql(query)
        query.add_where(SQL(
            "(%s IS NOT TRUE OR %s IS NOT NULL)",
            SQL.identifier(alias, "reconciled"), SQL.identifier(LATER_ALIAS, "line_id"),
        ))
        query.add_where(SQL("%s <> 0", residual))
        if comp.options.search:
            from ..engine.search import detail_condition  # noqa: PLC0415 - avoid import cycle at load
            query.add_where(detail_condition(comp.env, query.table, comp.options.search, comp.options.company_ids))
        return query

    def _ag_residual_sql(self, query):
        alias = query.table._alias
        return SQL("(%s + COALESCE(%s, 0))", SQL.identifier(alias, "amount_residual"),
                   SQL.identifier(LATER_ALIAS, "amount"))

    def _ag_bucket_sql(self, comp, query):
        basis, interval, periods = self._ag_params(comp)
        alias = query.table._alias
        reference = "date_maturity" if basis == "due_date" else "invoice_date"
        age = SQL("(%s - COALESCE(%s, %s))", comp.options.date_to, SQL.identifier(alias, reference),
                  SQL.identifier(alias, "date"))
        return SQL(
            "CASE WHEN %(age)s <= 0 THEN 0 WHEN %(age)s > %(last)s THEN %(older)s "
            "ELSE CEIL(%(age)s::numeric / %(n)s)::int END",
            age=age, last=interval * periods, older=periods + 1, n=interval,
        )

    # ------------------------------------------------------------------ #
    # Columns and lines
    # ------------------------------------------------------------------ #
    def _ledgerline_columns_spec(self, comp):
        _ = self.env._
        basis, interval, periods = self._ag_params(comp)
        group = comp.column_groups[0]
        spec = [("invoice_date", _("Invoice Date"), "date", True), ("date_maturity", _("Due Date"), "date", True),
                ("not_due", _("Not Due"), "monetary", False)]
        for k in range(1, periods + 1):
            spec.append((f"period{k}", f"{(k - 1) * interval + 1}–{k * interval}", "monetary", False))
        spec += [("older", _("Older"), "monetary", False), ("total", _("Total"), "monetary", False)]
        return [
            {
                "key": f"{group['key']}:{key}",
                "label": label,
                "group_key": group["key"],
                "group_label": group["label"],
                "expression_label": key,
                "figure_type": figure,
                "blank_if_zero": True,
                "sortable": not detail_only,
                "detail_only": detail_only,
            }
            for key, label, figure, detail_only in spec
        ]

    def _ledgerline_compute(self, report, comp):
        columns = self._ledgerline_columns_spec(comp)
        _basis, _interval, periods = self._ag_params(comp)
        width = len(columns)
        first_amount = 2  # columns 0-1 are document dates
        query = self._ag_query(comp)
        alias = query.table._alias
        bucket = self._ag_bucket_sql(comp, query)
        residual = self._ag_residual_sql(query)
        query.groupby = SQL("%s, bucket", SQL.identifier(alias, "partner_id"))
        rows = self.env.execute_query(query.select(
            SQL.identifier(alias, "partner_id"),
            SQL("%s AS bucket", bucket),
            SQL("SUM(%s)", residual),
            SQL("COUNT(*)"),
        ))
        per_partner = {}
        for partner_id, bucket_index, amount, count in rows:
            entry = per_partner.setdefault(partner_id or False, {"v": [0.0] * (periods + 2), "count": 0})
            entry["v"][bucket_index] += self._ag_sign * (amount or 0.0)
            entry["count"] += count
        partners = self.env["res.partner"].with_context(active_test=False).sudo().browse(  # sudo: names only
            [p for p in per_partner if p])
        names = {p.id: p.display_name or "" for p in partners}
        names[False] = self.env._("Unknown Partner")
        binding = comp.options.digest()
        lines = []
        totals = [0.0] * width
        for partner_id in sorted(per_partner, key=lambda p: (p is False, (names.get(p) or "").lower())):
            entry = per_partner[partner_id]
            values = [None, None, *entry["v"], sum(entry["v"])]
            line_id = f"{self._ag_prefix}{partner_id or 'none'}"
            lines.append({
                "id": line_id,
                "parent": None,
                "name": names.get(partner_id, ""),
                "depth": 1,
                "hl": 1,
                "kind": "partner",
                "v": values,
                "fl": {},
                "audit": [False, False] + [True] * (width - first_amount),
                "foldable": True,
                "group": {
                    "count": entry["count"],
                    "initial": None,
                    "cursor_first": paging.encode_cursor(self.env, None, None, line_id, binding),
                    "cursor_last": paging.encode_cursor(self.env, None, None, line_id, binding),
                },
                "res_id": partner_id or False,
            })
            totals = [t + (v or 0.0) for t, v in zip(totals, values, strict=True)]
        lines.append({
            "id": "H:ag/total",
            "parent": None,
            "name": self.env._("Total"),
            "depth": 1,
            "hl": 0,
            "kind": "total",
            "v": [None, None, *totals[first_amount:]],
            "fl": {},
            "audit": [False] * width,
            "foldable": False,
        })
        result = {"columns": columns, "lines": lines, "warnings": []}
        if comp.options.search:
            result["search"] = {
                "needle": comp.options.search,
                "matched_lines": sum(e["count"] for e in per_partner.values()),
                "matched_groups": len(per_partner),
            }
        return result

    def _ag_partner(self, line_id):
        if not line_id or not line_id.startswith(self._ag_prefix):
            return None
        raw = line_id[len(self._ag_prefix):]
        return False if raw == "none" else int(raw)

    def _ledgerline_detail_query(self, report, comp, line_id):
        partner_id = self._ag_partner(line_id)
        if partner_id is None:
            return None
        _basis, _interval, periods = self._ag_params(comp)
        query = self._ag_query(comp, Domain("partner_id", "=", partner_id))
        alias = query.table._alias
        select = [
            ("move_id", SQL.identifier(alias, "move_id")),
            ("invoice_date", SQL.identifier(alias, "invoice_date")),
            ("date_maturity", SQL.identifier(alias, "date_maturity")),
            ("balance", self._ag_residual_sql(query)),
            ("bucket", self._ag_bucket_sql(comp, query)),
            ("partner_id", SQL.identifier(alias, "partner_id")),
        ]
        sign = self._ag_sign

        def to_row(row):
            amounts = [None] * (periods + 2)
            amounts[row["bucket"]] = sign * row["balance"]
            return {
                "id": f"{line_id}/aml:{row['_k_id']}",
                "v": [
                    (row["invoice_date"] or row["_k_date"]).isoformat(),
                    row["date_maturity"].isoformat() if row["date_maturity"] else None,
                    *amounts,
                    sign * row["balance"],
                ],
                "m": {"move_id": row["move_id"], "move_name": row["_k_name"], "aml_id": row["_k_id"],
                      "partner_id": row["partner_id"]},
            }

        return {"query": query, "select": select, "to_row": to_row, "running_balance": False}

    AUDIT_MAX_IDS = 20000

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        """Exactly the documents still open at the report date (same query as the
        figures, BR-AU-01); a bucket column keeps only its age bucket."""
        partner_id = self._ag_partner(line_id)
        if partner_id is None:
            return None
        _basis, _interval, periods = self._ag_params(comp)
        query = self._ag_query(comp, Domain("partner_id", "=", partner_id))
        label = column.get("label") or "total"
        buckets = {"not_due": 0, "older": periods + 1}
        buckets.update({f"period{k}": k for k in range(1, periods + 1)})
        if label in buckets:
            query.add_where(SQL("%s = %s", self._ag_bucket_sql(comp, query), buckets[label]))
        query.limit = self.AUDIT_MAX_IDS + 1
        ids = [row[0] for row in self.env.execute_query(query.select(query.table.id))]
        if len(ids) <= self.AUDIT_MAX_IDS:
            return Domain("id", "in", ids)
        # very large partners: open items (approximation documented in the user guide)
        date_to = comp.options.date_to
        rows = self.env.execute_query(SQL(
            "SELECT debit_move_id FROM account_partial_reconcile WHERE max_date > %(d)s "
            "UNION SELECT credit_move_id FROM account_partial_reconcile WHERE max_date > %(d)s", d=date_to))
        later_ids = [r[0] for r in rows]
        return (self._ag_scope(comp) & Domain("partner_id", "=", partner_id)
                & (Domain("reconciled", "=", False) | Domain("id", "in", later_ids)))

    def _ledgerline_line_actions(self, report, comp, line):
        return []


class LedgerlineHandlerAgedReceivable(models.AbstractModel):
    _name = "ledgerline.handler.aged.receivable"
    _inherit = "ledgerline.handler.aged"
    _description = "Aged Receivable Handler"


class LedgerlineHandlerAgedPayable(models.AbstractModel):
    _name = "ledgerline.handler.aged.payable"
    _inherit = "ledgerline.handler.aged"
    _description = "Aged Payable Handler"

    _ag_account_type = "liability_payable"
    _ag_sign = -1
    _ag_prefix = "H:ap/partner_id:"
