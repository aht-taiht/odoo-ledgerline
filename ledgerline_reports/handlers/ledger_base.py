# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Common base of "ledger" reports: one group line per account / partner with
opening balance + period movements from one ``AccountSegmentUnit`` scan, and
journal items served by keyset pages (General Ledger, Partner Ledger).
"""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

from ..engine import dates, paging
from ..engine.computation import INCOME_EXPENSE_GROUPS
from ..engine.search import detail_condition

PARTNER_ALIAS = "ledgerline_partner"


def carries_balance(account_type):
    """``include_initial_balance`` semantics of Community, from the type only."""
    group = account_type.split("_", 1)[0] if account_type else ""
    return group not in INCOME_EXPENSE_GROUPS and account_type != "equity_unaffected"


class LedgerlineHandlerLedger(models.AbstractModel):
    _name = "ledgerline.handler.ledger"
    _inherit = "ledgerline.report.handler"
    _description = "Ledger Handler (base)"

    # Subclasses override ------------------------------------------------
    _ll_group_field = "account_id"
    _ll_prefix = "H:gl/account_id:"
    _ll_total_id = "H:gl/total"
    _ll_kind = "account"
    _ll_has_opening = True

    def _ll_columns(self, comp):
        """``[(key, label, figure_type, detail_only)]``; must contain debit, credit, balance."""
        raise NotImplementedError

    def _ll_scope_domain(self, comp):
        """Extra domain of the whole report (e.g. receivable/payable accounts)."""
        return None

    def _ll_opening_intervals(self, comp, account_type):
        """Intervals summed into the opening balance of a group."""
        df = comp.options.date_from
        return [(None, df - dates.ONE_DAY)]

    def _ll_group_names(self, comp, keys):
        raise NotImplementedError

    def _ll_detail_select(self, comp, query):
        """``[(name, SQL)]`` added to the detail page query (joins allowed)."""
        raise NotImplementedError

    def _ll_detail_values(self, comp, row):
        """Values of a detail row aligned with the columns (balance is filled by the client)."""
        raise NotImplementedError

    # Generic implementation ---------------------------------------------
    def _ledgerline_search_mode(self):
        return "server"

    def _ledgerline_ignores_comparison(self):
        return True

    def _ledgerline_columns_spec(self, comp):
        group = comp.column_groups[0]
        return [
            {
                "key": f"{group['key']}:{key}",
                "label": label,
                "group_key": group["key"],
                "group_label": group["label"],
                "expression_label": key,
                "figure_type": figure,
                "blank_if_zero": key in ("debit", "credit"),
                "sortable": key in ("debit", "credit"),
                "detail_only": detail_only,
            }
            for key, label, figure, detail_only in self._ll_columns(comp)
        ]

    def _ll_group_value(self, line_id):
        """Group value of a line id; ``False`` = "no partner"; ``None`` = not a group line."""
        if not line_id or not line_id.startswith(self._ll_prefix):
            return None
        raw = line_id[len(self._ll_prefix):]
        if raw == "none":
            return False
        try:
            return int(raw)
        except ValueError:
            return None

    def _ll_line_id(self, value):
        return f"{self._ll_prefix}{value if value else 'none'}"

    def _ll_group_domain(self, value):
        return Domain(self._ll_group_field, "=", value or False)

    def _ll_search_sql(self, comp):
        needle = comp.options.search
        if not needle:
            return None
        return lambda table: detail_condition(comp.env, table, needle, comp.options.company_ids)

    def _ll_totals(self, comp, with_search=True):
        """``{group_value: {"initial", "debit", "credit", "balance", "count"}}``"""
        df, dt = comp.options.date_from, comp.options.date_to
        fy_start = comp.fiscal_year(df)[0]
        period = (df, dt)
        search_sql = self._ll_search_sql(comp) if with_search else None
        if search_sql or not self._ll_has_opening:
            intervals = [period]  # opening balances make no sense on a filtered ledger
        else:
            intervals = [(None, fy_start - dates.ONE_DAY), (fy_start, df - dates.ONE_DAY), period]
        groupby = () if self._ll_group_field == "account_id" else (self._ll_group_field,)
        rows, segments = comp.account_segments(
            intervals, groupby=groupby, domain=self._ll_scope_domain(comp), extra_sql=search_sql)
        account_ids = {account_id for (_c, account_id, _g) in rows}
        types = {acc.id: acc.account_type
                 for acc in self.env["account.account"].sudo().browse(account_ids)}  # sudo: types only
        totals = {}
        for (_company, account_id, gkey), segs in rows.items():
            value = account_id if not groupby else (gkey[0] or False)
            entry = totals.setdefault(value, {"initial": 0.0, "debit": 0.0, "credit": 0.0, "balance": 0.0, "count": 0})
            if not search_sql and self._ll_has_opening:
                for interval in self._ll_opening_intervals(comp, types.get(account_id)):
                    for seg in segments.segments(interval):
                        entry["initial"] += segs.get(seg, [0.0])[0]
            for seg in segments.segments(period):
                values = segs.get(seg)
                if values:
                    entry["balance"] += values[0]
                    entry["debit"] += values[1]
                    entry["credit"] += values[2]
                    entry["count"] += values[3]
        return totals

    def _ledgerline_compute(self, report, comp):
        columns = self._ledgerline_columns_spec(comp)
        index = {col["expression_label"]: i for i, col in enumerate(columns)}
        totals = self._ll_totals(comp)
        names = self._ll_group_names(comp, list(totals))
        binding = comp.options.digest()
        searching = bool(comp.options.search)
        lines = []
        sums = {"debit": 0.0, "credit": 0.0, "balance": 0.0}
        for value in sorted(totals, key=lambda v: names.get(v, ("￿",))):
            entry = totals[value]
            initial = comp.round(entry["initial"])
            if comp.is_zero(initial) and not entry["count"]:
                continue
            debit = entry["debit"] + (initial if initial > 0 else 0.0)
            credit = entry["credit"] + (-initial if initial < 0 else 0.0)
            ending = initial + entry["balance"]
            line_id = self._ll_line_id(value)
            values = [None] * len(columns)
            values[index["debit"]] = debit
            values[index["credit"]] = credit
            values[index["balance"]] = ending
            audit = [key in ("debit", "credit", "balance") for key in index]
            lines.append({
                "id": line_id,
                "parent": None,
                "name": names.get(value, ("", ""))[-1],
                "code": names.get(value, ("", ""))[0],
                "depth": 1,
                "hl": 1,
                "kind": self._ll_kind,
                "v": values,
                "fl": {},
                "audit": audit,
                "foldable": bool(entry["count"]),
                "group": {
                    "count": entry["count"],
                    "initial": None if searching else initial,
                    "cursor_first": paging.encode_cursor(self.env, None, None if searching else initial, line_id, binding),
                    "cursor_last": paging.encode_cursor(self.env, None, None if searching else ending, line_id, binding),
                },
                "actions": self._ledgerline_line_actions(report, comp, {"id": line_id, "value": value}),
                "res_id": value or False,
            })
            sums["debit"] += debit
            sums["credit"] += credit
            sums["balance"] += ending
        total = [None] * len(columns)
        for key, amount in sums.items():
            total[index[key]] = amount
        lines.append({
            "id": self._ll_total_id,
            "parent": None,
            "name": self.env._("Total"),
            "depth": 1,
            "hl": 0,
            "kind": "total",
            "v": total,
            "fl": {},
            "audit": [False] * len(columns),
            "foldable": False,
        })
        result = {"columns": columns, "lines": lines, "warnings": []}
        if searching:
            result["search"] = {
                "needle": comp.options.search,
                "matched_lines": sum(t["count"] for t in totals.values()),
                "matched_groups": len(lines) - 1,
            }
        return result

    # ------------------------------------------------------------------ #
    # Detail lines
    # ------------------------------------------------------------------ #
    def _ll_detail_base_query(self, comp, group_domain):
        domain = comp.base_domain(comp.options.date_from, comp.options.date_to) & group_domain
        scope = self._ll_scope_domain(comp)
        if scope is not None:
            domain &= scope
        query = comp.aml_query(domain)
        if comp.options.search:
            query.add_where(detail_condition(comp.env, query.table, comp.options.search, comp.options.company_ids))
        return query

    def _ll_partner_join(self, query):
        alias = query.table._alias
        query.add_join(
            "LEFT JOIN", PARTNER_ALIAS, SQL.identifier("res_partner"),
            SQL("%s = %s", SQL.identifier(PARTNER_ALIAS, "id"), SQL.identifier(alias, "partner_id")),
        )

    def _ll_common_select(self, query):
        col = lambda name: SQL.identifier(query.table._alias, name)  # noqa: E731
        return [
            ("move_id", col("move_id")),
            ("debit", col("debit")),
            ("credit", col("credit")),
            ("balance", col("balance")),
            ("currency_id", col("currency_id")),
            ("company_currency_id", col("company_currency_id")),
            ("amount_currency", col("amount_currency")),
            ("partner_id", col("partner_id")),
        ]

    def _ledgerline_detail_query(self, report, comp, line_id):
        value = self._ll_group_value(line_id)
        if value is None:
            return None
        query = self._ll_detail_base_query(comp, self._ll_group_domain(value))
        select = self._ll_common_select(query) + self._ll_detail_select(comp, query)

        def to_row(row):
            foreign = row["currency_id"] and row["currency_id"] != row["company_currency_id"]
            return {
                "id": f"{line_id}/aml:{row['_k_id']}",
                "v": self._ll_detail_values(comp, dict(row, _foreign=foreign)),
                "m": {
                    "move_id": row["move_id"],
                    "move_name": row["_k_name"],
                    "partner_id": row["partner_id"],
                    "currency_id": row["currency_id"] if foreign else None,
                    "aml_id": row["_k_id"],
                },
            }

        return {"query": query, "select": select, "to_row": to_row, "running_balance": not comp.options.search}

    def _ledgerline_first_pages(self, report, comp, groups, limit):
        """First page of many groups in one windowed query (BR-PG-06, Q20).

        ``groups``: ``[{"line_id", "cursor"}]`` — the signed "first" cursor of each
        group line carries its opening balance (no extra scan).
        """
        binding = comp.options.digest()
        wanted, starts = {}, {}
        for group in groups:
            value = self._ll_group_value(group.get("line_id"))
            if value is None:
                continue
            start = None
            if group.get("cursor"):
                _key, start = paging.decode_cursor(self.env, group["cursor"], group["line_id"], binding)
            wanted[group["line_id"]] = value
            starts[group["line_id"]] = start
        if not wanted:
            return {}
        values = set(wanted.values())
        group_domain = Domain(self._ll_group_field, "in", sorted(v for v in values if v))
        if False in values:
            group_domain |= Domain(self._ll_group_field, "=", False)
        query = self._ll_detail_base_query(comp, group_domain)
        alias = query.table._alias
        select = self._ll_common_select(query) + self._ll_detail_select(comp, query)
        group_col = SQL.identifier(alias, self._ll_group_field)
        key_cols = [
            SQL("%s AS _k_date", SQL.identifier(alias, "date")),
            SQL("COALESCE(%s, '') AS _k_name", SQL.identifier(alias, "move_name")),
            SQL("%s AS _k_id", SQL.identifier(alias, "id")),
            SQL("%s AS _group", group_col),
            SQL(
                "ROW_NUMBER() OVER (PARTITION BY %s ORDER BY %s, COALESCE(%s, ''), %s) AS _rn",
                group_col, SQL.identifier(alias, "date"), SQL.identifier(alias, "move_name"), SQL.identifier(alias, "id"),
            ),
        ]
        inner = query.select(*key_cols, *[SQL("%s AS %s", expr, SQL.identifier(name)) for name, expr in select])
        rows = self.env.execute_query_dict(SQL(
            "SELECT * FROM (%s) ranked WHERE _rn <= %s ORDER BY _group, _rn", inner, limit + 1))
        by_group = {}
        for row in rows:
            by_group.setdefault(row["_group"] or False, []).append(row)
        result = {}
        for line_id, value in wanted.items():
            spec_rows = by_group.get(value, [])
            has_more = len(spec_rows) > limit
            spec_rows = spec_rows[:limit]
            paging.attach_running_balance(spec_rows, direction="first", start_balance=starts[line_id])
            to_row = self._ledgerline_detail_query(report, comp, line_id)["to_row"]
            out = []
            for row in spec_rows:
                item = to_row(row)
                item["rb"] = row.get("rb")
                out.append(item)
            result[line_id] = {
                "line_id": line_id,
                "direction": "first",
                "sort": "date",
                "rows": out,
                "has_prev": False,
                "has_next": has_more,
                "cursor_prev": None,
                "cursor_next": paging.encode_cursor(
                    self.env, paging.row_key(spec_rows[-1]), spec_rows[-1].get("rb"), line_id, binding)
                if spec_rows else None,
            }
        return result

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        value = self._ll_group_value(line_id)
        if value is None or comp.options.search:
            return None  # search conditions are SQL only
        domain = comp.base_domain(None, comp.options.date_to) & self._ll_group_domain(value)
        scope = self._ll_scope_domain(comp)
        if scope is not None:
            domain &= scope
        if column["label"] in ("debit", "credit"):
            # period movements only (the opening balance has its own line)
            domain &= Domain("date", ">=", comp.options.date_from)
        else:
            domain &= self._ll_opening_lower_bound(comp, value)
        return domain

    def _ll_opening_lower_bound(self, comp, value):
        return Domain.TRUE
