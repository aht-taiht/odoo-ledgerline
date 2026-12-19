# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Generic Tax Report and its two Community variants (BR-TX-01..04).

Dynamic lines Sales / Purchases -> tax (group taxes unfold to their children):
Net = Σ balance of base lines whose ``tax_ids`` contain the tax, Tax = Σ balance
of tax lines (``tax_line_id``); sales shown positive. One ``UNION ALL`` round
trip. Country tax returns (variants with lines) use the definition engine.
"""
from collections import defaultdict

from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL

PREFIX = "H:tx/"


class LedgerlineHandlerGenericTax(models.AbstractModel):
    _name = "ledgerline.handler.generic.tax"
    _inherit = "ledgerline.report.handler"
    _description = "Generic Tax Report Handler"

    def _gt_layout(self, report):
        """``tax`` (Sales/Purchases -> tax), ``account_tax`` or ``tax_account``."""
        xmlid = report.get_external_id().get(report.id, "")
        if xmlid.endswith("generic_tax_report_account_tax"):
            return "account_tax"
        if xmlid.endswith("generic_tax_report_tax_account"):
            return "tax_account"
        return "tax"

    def _ledgerline_compute(self, report, comp):
        if report.line_ids:
            return super()._ledgerline_compute(report, comp)  # country tax return
        layout = self._gt_layout(report)
        columns = []
        for group in comp.column_groups:
            for key, label in (("net", self.env._("Net")), ("tax", self.env._("Tax"))):
                columns.append({
                    "key": f"{group['key']}:{key}", "label": label, "group_key": group["key"],
                    "group_label": group["label"], "expression_label": key, "figure_type": "monetary",
                    "blank_if_zero": False, "sortable": True,
                })
        data = self._gt_fetch(comp)
        taxes = self.env["account.tax"].with_context(active_test=False).sudo().browse(  # sudo: names/structure only
            list({tax_id for (tax_id, _a, _g) in data}))
        accounts = self.env["account.account"].with_company(comp.company).sudo().browse(  # sudo: types only
            list({account_id for (_t, account_id, _g) in data}))
        groups = [g["key"] for g in comp.column_groups]
        width = len(columns)

        def vals(entries):
            out = [0.0] * width
            for gi, gkey in enumerate(groups):
                for entry in entries:
                    out[2 * gi] += entry.get((gkey, "net"), 0.0)
                    out[2 * gi + 1] += entry.get((gkey, "tax"), 0.0)
            return out

        # amounts per (tax, account): {(group, kind): amount}, sales sign flipped
        amounts = defaultdict(lambda: defaultdict(float))
        # a child of a group tax may have the use 'none': it takes the sign of its group (F-16)
        group_use = {child.id: group.type_tax_use for group in taxes.filtered(lambda t: t.amount_type == "group")
                     for child in group.children_tax_ids}
        for (tax_id, account_id, gkey), (net, tax) in data.items():
            tax_rec = taxes.browse(tax_id)
            use = tax_rec.type_tax_use if tax_rec.type_tax_use != "none" else group_use.get(tax_id, "none")
            sign = -1 if use == "sale" else 1
            amounts[(tax_id, account_id)][(gkey, "net")] += sign * net
            amounts[(tax_id, account_id)][(gkey, "tax")] += sign * tax
        lines = []

        def add(line_id, name, parent, depth, entries, kind="group", foldable=False, hl=2):
            lines.append({"id": line_id, "parent": parent, "name": name, "depth": depth, "hl": hl,
                          "kind": kind, "v": vals(entries), "fl": {}, "audit": [True] * width,
                          "foldable": foldable})

        tax_name = {t.id: t.display_name for t in taxes}
        account_name = {a.id: a.display_name for a in accounts}
        if layout == "tax":
            for use, label in (("sale", self.env._("Sales")), ("purchase", self.env._("Purchases"))):
                use_taxes = [t for t in taxes if t.type_tax_use == use]
                if not use_taxes:
                    continue
                section_id = f"{PREFIX}{use}"
                add(section_id, label, None, 1, [v for (t, _a), v in amounts.items() if t in {x.id for x in use_taxes}],
                    kind="line", hl=0)
                for tax in sorted(use_taxes, key=lambda t: (t.sequence, t.name)):
                    if tax.amount_type == "group" or any(tax.id in t.children_tax_ids.ids for t in use_taxes):
                        if tax.amount_type != "group":
                            continue  # shown under its group
                    tax_id = f"{section_id}/tax:{tax.id}"
                    entries = [v for (t, _a), v in amounts.items() if t == tax.id]
                    children = tax.children_tax_ids.filtered(lambda c: c.id in tax_name)
                    child_entries = [v for (t, _a), v in amounts.items() if t in children.ids] if children else []
                    add(tax_id, tax_name[tax.id], section_id, 2, entries + child_entries, foldable=bool(children))
                    for child in children:
                        add(f"{tax_id}/tax:{child.id}", tax_name[child.id], tax_id, 3,
                            [v for (t, _a), v in amounts.items() if t == child.id])
        else:
            outer_is_account = layout == "account_tax"
            outer_keys = sorted({(a if outer_is_account else t) for (t, a) in amounts},
                                key=lambda k: (account_name if outer_is_account else tax_name).get(k, ""))
            for outer in outer_keys:
                outer_id = f"{PREFIX}{'account' if outer_is_account else 'tax'}:{outer}"
                inner_keys = sorted({(t if outer_is_account else a) for (t, a) in amounts
                                     if (a if outer_is_account else t) == outer},
                                    key=lambda k: (tax_name if outer_is_account else account_name).get(k, ""))
                add(outer_id, (account_name if outer_is_account else tax_name).get(outer, ""), None, 1,
                    [v for (t, a), v in amounts.items() if (a if outer_is_account else t) == outer], foldable=True, hl=1)
                for inner in inner_keys:
                    key = (inner, outer) if outer_is_account else (outer, inner)
                    add(f"{outer_id}/{'tax' if outer_is_account else 'account'}:{inner}",
                        (tax_name if outer_is_account else account_name).get(inner, ""), outer_id, 2, [amounts[key]])
        for line in lines:
            line["audit"] = [False] * width if line["kind"] == "line" else line["audit"]
        return {"columns": columns, "lines": lines, "warnings": []}

    def _gt_fetch(self, comp):
        """``{(tax_id, account_id, column_group): (net, tax)}`` — one round trip."""
        selects = []
        rel = self.env["account.move.line"]._fields["tax_ids"]
        for group in comp.column_groups:
            domain = comp.base_domain(group["date_from"], group["date_to"])
            base_query = comp.aml_query(domain)
            alias = base_query.table._alias
            rel_alias = "ledgerline_tax_rel"
            base_query.add_join("JOIN", rel_alias, SQL.identifier(rel.relation), SQL(
                "%s = %s", SQL.identifier(rel_alias, rel.column1), SQL.identifier(alias, "id")))
            base_query.groupby = SQL("1, 2")
            selects.append(base_query.select(
                SQL.identifier(rel_alias, rel.column2), SQL.identifier(alias, "account_id"),
                SQL("%s::text", group["key"]), SQL("SUM(%s)", SQL.identifier(alias, "balance")), SQL("0::numeric")))
            tax_query = comp.aml_query(domain & Domain("tax_line_id", "!=", False))
            talias = tax_query.table._alias
            tax_query.groupby = SQL("1, 2")
            selects.append(tax_query.select(
                SQL.identifier(talias, "tax_line_id"), SQL.identifier(talias, "account_id"),
                SQL("%s::text", group["key"]), SQL("0::numeric"), SQL("SUM(%s)", SQL.identifier(talias, "balance"))))
        result = defaultdict(lambda: [0.0, 0.0])
        sql = SQL(" UNION ALL ").join(SQL("(%s)", s) for s in selects)
        for tax_id, account_id, gkey, net, tax in self.env.execute_query(sql):
            entry = result[(tax_id, account_id, gkey)]
            entry[0] += net or 0.0
            entry[1] += tax or 0.0
        return {k: tuple(v) for k, v in result.items()}

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        if report.line_ids or not line_id or not line_id.startswith(PREFIX) or not column.get("group"):
            return None
        group = column["group"]
        domain = comp.base_domain(group["date_from"], group["date_to"])
        tax_ids, account_ids = [], []
        for part in line_id[len(PREFIX):].split("/"):
            kind, _sep, value = part.partition(":")
            if kind == "tax":
                tax_ids = [int(value)]
            elif kind == "account":
                account_ids = [int(value)]
        if not tax_ids:
            return None
        tax = self.env["account.tax"].browse(tax_ids)
        if tax.amount_type == "group":
            tax_ids += tax.children_tax_ids.ids
        if column["label"] == "net":
            domain &= Domain("tax_ids", "in", tax_ids[:1])
        else:
            domain &= Domain("tax_line_id", "in", tax_ids)
        if account_ids:
            domain &= Domain("account_id", "in", account_ids)
        return domain
