# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""List of VAT invoices (bảng kê hoá đơn): sales then purchases, one group per VAT rate, by the date of the invoice.

Figures are in company currency from the journal items of posted invoices and credit notes (a credit note lowers the
base and the tax of its rate). An invoice is counted once however many lines it has; with two taxes on a line the
first percentage tax gives its rate.
"""
from odoo import models
from odoo.addons.l10n_vn_tt99_ledgers.handlers import vn_lines
from odoo.tools import SQL

SECTIONS = (   # key, move types, sign turning the balance of the items into a positive amount
    ("sale", ("out_invoice", "out_refund"), -1),
    ("purchase", ("in_invoice", "in_refund"), 1),
)


class LedgerlineHandlerVnVatListing(models.AbstractModel):
    _name = "ledgerline.handler.vn.vat.listing"
    _inherit = ["ledgerline.handler.ledger", "ledgerline.handler.vn.base"]
    _description = "Vietnam VAT Invoice Listing Handler"
    _ll_group_field = "move_id"
    _ll_prefix = "H:vn_vat/"
    _ll_total_id = "H:vn_vat/total"
    _ll_kind = "vat_rate"
    _ll_has_opening = False

    def _ll_columns(self, comp):
        _ = self.env._
        return [
            ("date", _("Invoice date"), "date", True),
            ("voucher", _("Invoice number"), "string", True),
            ("partner", _("Partner"), "string", True),
            ("vat", _("Tax code"), "string", True),
            ("count", _("Invoices"), "integer", False),
            ("base", _("Taxable amount"), "monetary", False),
            ("tax", _("VAT"), "monetary", False),
        ]

    def _ledgerline_columns_spec(self, comp):
        columns = super()._ledgerline_columns_spec(comp)
        for column in columns:
            column["blank_if_zero"] = False
            column["sortable"] = False
        return columns

    # ------------------------------------------------------------------ #
    def _vn_items(self, comp, section=None, rate=None):
        """SQL of the (invoice, rate) figures: one row per invoice and VAT rate with its base and tax."""
        tax_rel = self.env["account.move.line"]._fields["tax_ids"]
        options = comp.options
        company_ids = list(options.company_ids)
        # Raw SQL skips the record rules of the reader: keep only the invoices and journal items the ORM lets them read.
        readable_lines = self.env["account.move.line"]._search(
            [("company_id", "in", company_ids), ("parent_state", "=", "posted")]).subselect()
        parts = []
        for key, move_types, sign in SECTIONS:
            if section and section != key:
                continue
            readable_moves = self.env["account.move"]._search([
                ("company_id", "in", company_ids), ("state", "=", "posted"), ("move_type", "in", list(move_types)),
                ("invoice_date", ">=", options.date_from), ("invoice_date", "<=", options.date_to)]).subselect()
            parts.append(SQL(
                "SELECT %s AS section, m.id AS move_id, m.invoice_date AS d, COALESCE(m.name, '') AS name, "
                "m.partner_id AS partner_id, items.rate AS rate, SUM(%s * items.base) AS base, SUM(%s * items.tax) AS tax "
                "FROM account_move m JOIN ("
                "  SELECT a.move_id, COALESCE((SELECT t.amount FROM %s r JOIN account_tax t ON t.id = r.%s "
                "    WHERE r.%s = a.id AND t.amount_type = 'percent' ORDER BY t.id LIMIT 1), 0) AS rate, "
                "    a.balance AS base, 0::numeric AS tax FROM account_move_line a "
                "    WHERE a.display_type = 'product' AND a.id IN %s "
                "  UNION ALL "
                "  SELECT a.move_id, t.amount, 0::numeric, a.balance FROM account_move_line a "
                "    JOIN account_tax t ON t.id = a.tax_line_id "
                "    WHERE a.display_type = 'tax' AND t.amount_type = 'percent' AND a.id IN %s"
                ") items ON items.move_id = m.id "
                "WHERE m.state = 'posted' AND m.move_type IN %s AND m.company_id IN %s "
                "AND m.invoice_date >= %s AND m.invoice_date <= %s AND m.id IN %s %s "
                "GROUP BY m.id, m.invoice_date, m.name, m.partner_id, items.rate",
                key, sign, sign, SQL.identifier(tax_rel.relation), SQL.identifier(tax_rel.column2),
                SQL.identifier(tax_rel.column1), readable_lines, readable_lines,
                move_types, tuple(company_ids), options.date_from, options.date_to, readable_moves,
                SQL("AND items.rate = %s", rate) if rate is not None else SQL("")))
        return SQL(" UNION ALL ").join(SQL("(%s)", part) for part in parts)

    def _vn_line_id(self, section, rate=None):
        return f"{self._ll_prefix}{section}" if rate is None else f"{self._ll_prefix}{section}:{rate:g}"

    def _vn_parse(self, line_id):
        """``(section, rate)`` of a group line id, ``None`` otherwise."""
        if not line_id or not line_id.startswith(self._ll_prefix) or line_id == self._ll_total_id:
            return None
        section, _sep, rate = line_id[len(self._ll_prefix):].partition(":")
        try:
            return (section, float(rate)) if rate else None
        except ValueError:
            return None

    def _ledgerline_compute(self, report, comp):
        columns = self._ledgerline_columns_spec(comp)
        index = {c["expression_label"]: i for i, c in enumerate(columns)}
        titles = {"sale": self.env._("A. Sales invoices"), "purchase": self.env._("B. Purchase invoices")}
        rows = self.env.execute_query_dict(SQL(
            "SELECT section, rate, COUNT(*) AS count, SUM(base) AS base, SUM(tax) AS tax FROM (%s) items "
            "GROUP BY section, rate ORDER BY section, rate", self._vn_items(comp)))
        invoices = dict(self.env.execute_query(SQL(
            "SELECT section, COUNT(DISTINCT move_id) FROM (%s) items GROUP BY section", self._vn_items(comp))))
        lines = []
        for key, _types, _sign in SECTIONS:
            members = [r for r in rows if r["section"] == key]
            values = [None] * len(columns)
            values[index["count"]] = invoices.get(key, 0)
            values[index["base"]] = float(sum(r["base"] for r in members))
            values[index["tax"]] = float(sum(r["tax"] for r in members))
            lines.append({
                "id": f"{self._ll_prefix}{key}", "parent": None, "name": titles[key], "code": key, "depth": 1, "hl": 0,
                "kind": "section", "v": values, "fl": {}, "audit": [False] * len(columns), "foldable": False})
            for row in members:
                values = [None] * len(columns)
                values[index["count"]], values[index["base"]], values[index["tax"]] = (
                    row["count"], float(row["base"]), float(row["tax"]))
                line_id = self._vn_line_id(key, float(row["rate"]))
                name = (self.env._("Sales invoices at %(rate)s%% VAT", rate=f"{float(row['rate']):g}") if key == "sale"
                        else self.env._("Purchase invoices at %(rate)s%% VAT", rate=f"{float(row['rate']):g}"))
                line = vn_lines.group_line(
                    self.env, comp, line_id, name=name, code=f"{key}:{float(row['rate']):g}", kind="vat_rate",
                    values=values, count=row["count"])
                line["parent"], line["depth"], line["hl"] = f"{self._ll_prefix}{key}", 2, 1
                lines.append(line)
        return {"columns": columns, "lines": lines, "warnings": []}

    def _ledgerline_detail_rows(self, report, comp, line_id, key, direction, limit):
        parsed = self._vn_parse(line_id)
        if not parsed:
            return None
        section, rate = parsed
        backwards = direction in ("prev", "last")
        rows = self.env.execute_query_dict(SQL(
            "SELECT i.d AS _k_date, i.name AS _k_name, i.move_id AS _k_id, i.base, i.tax, p.name AS partner_name, "
            "p.vat AS vat, i.partner_id FROM (%s) i LEFT JOIN res_partner p ON p.id = i.partner_id",
            self._vn_items(comp, section, rate)))
        rows = sorted(rows, key=lambda r: (r["_k_date"], r["_k_name"], r["_k_id"]))
        if key is not None and direction in ("next", "prev"):
            rows = [r for r in rows if ((r["_k_date"], r["_k_name"], r["_k_id"]) < tuple(key)) == backwards
                    and (r["_k_date"], r["_k_name"], r["_k_id"]) != tuple(key)]
        has_more = len(rows) > limit
        rows = rows[-limit:] if backwards else rows[:limit]
        for row in rows:
            row["balance"] = 0.0
            row["id"] = f"{line_id}/move:{row['_k_id']}"
            row["v"] = [row["_k_date"].isoformat(), row["_k_name"], row["partner_name"] or "", row["vat"] or "", None,
                        float(row["base"]), float(row["tax"])]
            row["m"] = {"move_id": row["_k_id"], "move_name": row["_k_name"], "partner_id": row["partner_id"],
                        "currency_id": None, "aml_id": None}
        return rows, has_more

    def _ledgerline_first_pages(self, report, comp, groups, limit):
        return vn_lines.first_pages(self, report, comp, groups, limit)

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        return None

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("LIST OF VAT INVOICES"), "VAT-BK", landscape=False,
                                  numbered=False)
