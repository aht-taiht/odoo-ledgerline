# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Inventory ledger by product ("nhập - xuất - tồn"): opening, receipts, issues and closing, quantity and value.

The figures come from the valued stock moves (done, entering or leaving the company: ``is_in`` / ``is_out``). The value of
a move is signed by Odoo (receipts positive, issues negative); the quantity is the done quantity in the unit of the product,
signed by the direction of the move. One group per product with the eight figures; the card of the product lists its moves
with the running quantity and value (a window function over the moves of the product, so the page does not depend on a
cursor balance).
"""
from odoo import models
from odoo.addons.l10n_vn_tt99_ledgers.handlers import vn_lines
from odoo.tools import SQL

FIGURES = ("open_qty", "open_value", "in_qty", "in_value", "out_qty", "out_value", "close_qty", "close_value")


class LedgerlineHandlerVnStock(models.AbstractModel):
    _name = "ledgerline.handler.vn.stock"
    _inherit = ["ledgerline.handler.ledger", "ledgerline.handler.vn.base"]
    _description = "Vietnam Inventory Ledger Handler"
    _ll_group_field = "product_id"
    _ll_prefix = "H:vn_stock/product_id:"
    _ll_total_id = "H:vn_stock/total"
    _ll_kind = "product"
    _ll_has_opening = False

    def _ll_columns(self, comp):
        _ = self.env._
        return [
            ("date", _("Date"), "date", True),
            ("voucher", _("Voucher"), "string", True),
            ("label", _("Description"), "string", True),
            ("open_qty", _("Opening quantity"), "float", False),
            ("open_value", _("Opening value"), "monetary", False),
            ("in_qty", _("Received quantity"), "float", False),
            ("in_value", _("Received value"), "monetary", False),
            ("out_qty", _("Issued quantity"), "float", False),
            ("out_value", _("Issued value"), "monetary", False),
            ("close_qty", _("Closing quantity"), "float", False),
            ("close_value", _("Closing value"), "monetary", False),
        ]

    def _ledgerline_columns_spec(self, comp):
        columns = super()._ledgerline_columns_spec(comp)
        for column in columns:
            column["blank_if_zero"] = column["figure_type"] in ("float", "monetary")
            column["sortable"] = False
        return columns

    # ------------------------------------------------------------------ #
    # The valued moves
    # ------------------------------------------------------------------ #
    def _vn_moves(self, comp, product_id=None):
        """SQL of the valued moves up to the end of the period: one row each with its local date, signed quantity (unit
        of the product) and signed value."""
        tz = self.env.context.get("tz") or self.env.user.tz or "UTC"
        # Raw SQL skips the record rules of the reader: keep only the moves the ORM lets them read.
        readable = self.env["stock.move"]._search(
            [("company_id", "in", list(comp.options.company_ids)), ("state", "=", "done")]).subselect()
        return SQL(
            "SELECT m.id, m.product_id, (m.date AT TIME ZONE 'UTC' AT TIME ZONE %s)::date AS d, "
            "COALESCE(m.reference, '') AS ref, COALESCE(m.origin, '') AS origin, m.is_in AS is_in, "
            "CASE WHEN m.is_in THEN 1 ELSE -1 END * m.quantity * mu.factor / pu.factor AS q, m.value AS v "
            "FROM stock_move m JOIN product_product pp ON pp.id = m.product_id "
            "JOIN product_template pt ON pt.id = pp.product_tmpl_id "
            "JOIN uom_uom mu ON mu.id = m.uom_id JOIN uom_uom pu ON pu.id = pt.uom_id "
            "WHERE m.state = 'done' AND (m.is_in OR m.is_out) AND m.company_id IN %s AND m.id IN %s %s",
            tz, tuple(comp.options.company_ids), readable,
            SQL("AND m.product_id = %s", product_id) if product_id else SQL(""))

    def _vn_product_totals(self, comp):
        df, dt = comp.options.date_from, comp.options.date_to
        rows = self.env.execute_query_dict(SQL(
            "WITH moves AS (%s) SELECT product_id, "
            "COALESCE(SUM(q) FILTER (WHERE d < %s), 0) AS open_qty, COALESCE(SUM(v) FILTER (WHERE d < %s), 0) AS open_value, "
            "COALESCE(SUM(q) FILTER (WHERE d >= %s AND is_in), 0) AS in_qty, "
            "COALESCE(SUM(v) FILTER (WHERE d >= %s AND is_in), 0) AS in_value, "
            "COALESCE(-SUM(q) FILTER (WHERE d >= %s AND NOT is_in), 0) AS out_qty, "
            "COALESCE(-SUM(v) FILTER (WHERE d >= %s AND NOT is_in), 0) AS out_value, "
            "COUNT(*) FILTER (WHERE d >= %s) AS count "
            "FROM moves WHERE d <= %s GROUP BY product_id",
            self._vn_moves(comp), df, df, df, df, df, df, df, dt))
        out = {}
        for row in rows:
            entry = {key: float(row[key]) for key in FIGURES[:6]}
            entry["close_qty"] = entry["open_qty"] + entry["in_qty"] - entry["out_qty"]
            entry["close_value"] = entry["open_value"] + entry["in_value"] - entry["out_value"]
            entry["count"] = row["count"]
            out[row["product_id"]] = entry
        return out

    def _ll_group_names(self, comp, keys):
        products = self.env["product.product"].with_context(active_test=False).sudo().browse(  # sudo: names only
            [k for k in keys if k])
        return {p.id: ((p.default_code or p.name or "").lower(), p.display_name or "") for p in products}

    # ------------------------------------------------------------------ #
    def _ledgerline_compute(self, report, comp):
        columns = self._ledgerline_columns_spec(comp)
        index = {c["expression_label"]: i for i, c in enumerate(columns)}
        totals = self._vn_product_totals(comp)
        names = self._ll_group_names(comp, list(totals))
        lines, sums = [], dict.fromkeys(("open_value", "in_value", "out_value", "close_value"), 0.0)
        for product_id in sorted(totals, key=lambda p: names.get(p, ("",))):
            entry = totals[product_id]
            if not entry["count"] and comp.is_zero(entry["open_value"]) and not entry["open_qty"]:
                continue
            values = [None] * len(columns)
            for key in FIGURES:
                values[index[key]] = entry[key]
            for key in sums:
                sums[key] += entry[key]
            name = names.get(product_id, ("", ""))
            lines.append(vn_lines.group_line(
                self.env, comp, self._ll_line_id(product_id), name=name[1], code=name[0], kind="product",
                values=values, count=entry["count"]))
        total = [None] * len(columns)
        for key, amount in sums.items():
            total[index[key]] = amount
        lines.append(vn_lines.total_line(self.env, self._ll_total_id, total))
        return {"columns": columns, "lines": lines, "warnings": []}

    def _ledgerline_detail_rows(self, report, comp, line_id, key, direction, limit):
        product_id = self._ll_group_value(line_id)
        if not product_id:
            return None
        df, dt = comp.options.date_from, comp.options.date_to
        backwards = direction in ("prev", "last")
        condition = SQL("")
        if key is not None and direction in ("next", "prev"):
            condition = SQL("WHERE (d, ref, id) %s (%s, %s, %s)", SQL("<" if backwards else ">"), *key)
        order = SQL("DESC") if backwards else SQL("ASC")
        rows = self.env.execute_query_dict(SQL(
            "WITH moves AS (%s), card AS (SELECT moves.*, "
            "(SELECT COALESCE(SUM(o.q), 0) FROM moves o WHERE o.d < %s) + SUM(q) OVER w AS rq, "
            "(SELECT COALESCE(SUM(o.v), 0) FROM moves o WHERE o.d < %s) + SUM(v) OVER w AS rv "
            "FROM moves WHERE d >= %s AND d <= %s "
            "WINDOW w AS (ORDER BY d, ref, id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)) "
            "SELECT d AS _k_date, ref AS _k_name, id AS _k_id, origin, is_in, q, v, rq, rv FROM card %s "
            "ORDER BY d %s, ref %s, id %s LIMIT %s",
            self._vn_moves(comp, product_id), df, df, df, dt, SQL(condition), order, order, order, limit + 1))
        # the condition above filters on the names of the card: rename for the keyset
        has_more = len(rows) > limit
        rows = rows[:limit]
        if backwards:
            rows.reverse()
        for row in rows:
            quantity, value = float(row["q"]), float(row["v"])
            receipt = row["is_in"]
            row["balance"] = 0.0
            row["id"] = f"{line_id}/move:{row['_k_id']}"
            row["v"] = [row["_k_date"].isoformat(), row["_k_name"], row["origin"], None, None,
                        quantity if receipt else None, value if receipt else None,
                        None if receipt else -quantity, None if receipt else -value,
                        float(row["rq"]), float(row["rv"])]
            row["m"] = {"move_id": False, "move_name": row["_k_name"], "partner_id": False, "currency_id": None,
                        "aml_id": None}
        return rows, has_more

    def _ledgerline_first_pages(self, report, comp, groups, limit):
        return vn_lines.first_pages(self, report, comp, groups, limit)

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        return None

    def _vn_statutory_form(self, source):
        # Appendix III of TT99: S11-DN (the card of a product under it is the S10-DN detail)
        return vn_lines.book_form(
            self.env, self.env._("DETAILED SUMMARY OF MATERIALS, TOOLS, PRODUCTS AND GOODS"), "S11-DN", landscape=True)
