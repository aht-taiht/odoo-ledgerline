# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Cash Flow Statement, direct method (BR-CF-01..05).

Cash accounts = ``asset_cash``. For every entry with a cash line in the period,
the cash moved is allocated to its non-cash lines in proportion of their
balance; since an entry is balanced this is exactly ``-balance`` of each
non-cash line, so the allocation is one GROUP BY on the counterpart accounts.
Transfers between two cash accounts have no non-cash line and drop out
(BR-CF-03). Counterparts are classified by the Community account tags
(operating/investing/financing), then by account type (BR-CF-02).
"""
from collections import defaultdict

from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL, format_amount

from ..engine import dates

PREFIX = "H:cf/"
SECTIONS = ("operating", "investing", "financing", "unclassified")
TYPE_SECTION = {
    "asset_receivable": "operating", "liability_payable": "operating", "asset_current": "operating",
    "asset_prepayments": "operating", "liability_current": "operating", "liability_credit_card": "operating",
    "income": "operating", "income_other": "operating", "expense": "operating", "expense_other": "operating",
    "expense_depreciation": "operating", "expense_direct_cost": "operating",
    "asset_fixed": "investing", "asset_non_current": "investing",
    "equity": "financing", "equity_retained": "financing", "liability_non_current": "financing",
}


class LedgerlineHandlerCashFlow(models.AbstractModel):
    _name = "ledgerline.handler.cash.flow"
    _inherit = "ledgerline.report.handler"
    _description = "Cash Flow Statement Handler"

    def _cf_cash_domain(self):
        return Domain("account_id.account_type", "=", "asset_cash")

    def _cf_tag_ids(self):
        tags = {}
        for section in ("operating", "investing", "financing"):
            tag = self.env.ref(f"account.account_tag_{section}", raise_if_not_found=False)
            if tag:
                tags[tag.id] = section
        return tags

    def _cf_flows(self, comp, group):
        """``{account_id: flow}`` for one column group (one query)."""
        df, dt = group["date_from"], group["date_to"]
        cash_moves = comp.aml_query(comp.base_domain(df, dt) & self._cf_cash_domain())
        query = comp.aml_query(comp.base_domain(df, dt) & ~self._cf_cash_domain())
        alias = query.table._alias
        query.add_where(SQL("%s IN %s", SQL.identifier(alias, "move_id"),
                            cash_moves.subselect(SQL.identifier(cash_moves.table._alias, "move_id"))))
        query.groupby = SQL("1")
        rows = self.env.execute_query(query.select(
            SQL.identifier(alias, "account_id"), SQL("-SUM(%s)", SQL.identifier(alias, "balance"))))
        return {account_id: amount or 0.0 for account_id, amount in rows}

    def _ledgerline_compute(self, report, comp):
        _ = self.env._
        groups = comp.column_groups
        columns = [{
            "key": f"{g['key']}:balance", "label": _("Balance"), "group_key": g["key"], "group_label": g["label"],
            "expression_label": "balance", "figure_type": "monetary", "blank_if_zero": False, "sortable": False,
        } for g in groups]
        # cash at beginning / end: one scan for every column group
        intervals = []
        for g in groups:
            intervals += [(None, g["date_from"] - dates.ONE_DAY), (None, g["date_to"])]
        rows, segments = comp.account_segments(intervals, domain=self._cf_cash_domain())
        begin, end = [], []
        for g in groups:
            b = e = 0.0
            for segs in rows.values():
                b += sum(segs.get(s, [0.0])[0] for s in segments.segments((None, g["date_from"] - dates.ONE_DAY)))
                e += sum(segs.get(s, [0.0])[0] for s in segments.segments((None, g["date_to"])))
            begin.append(b)
            end.append(e)
        flows = [self._cf_flows(comp, g) for g in groups]
        account_ids = set().union(*[set(f) for f in flows]) if flows else set()
        accounts = self.env["account.account"].with_company(comp.company).sudo().browse(  # sudo: tags and types only
            list(account_ids))
        tag_sections = self._cf_tag_ids()
        section_of = {}
        for account in accounts:
            section = next((tag_sections[t] for t in account.tag_ids.ids if t in tag_sections), None)
            section_of[account.id] = section or TYPE_SECTION.get(account.account_type, "unclassified")
        by_section = defaultdict(lambda: defaultdict(lambda: [0.0] * len(groups)))
        for gi, flow in enumerate(flows):
            for account_id, amount in flow.items():
                by_section[section_of[account_id]][account_id][gi] += amount

        labels = {
            "operating": _("Cash flows from operating activities"),
            "investing": _("Cash flows from investing activities"),
            "financing": _("Cash flows from financing activities"),
            "unclassified": _("Cash flows from unclassified activities"),
        }
        names = {a.id: a.display_name for a in accounts}
        lines = [self._cf_line(f"{PREFIX}begin", _("Cash and cash equivalents, beginning of period"), begin, hl=0)]
        for section in SECTIONS:
            members = by_section.get(section, {})
            if section == "unclassified" and not members:
                continue
            totals = [sum(v[i] for v in members.values()) for i in range(len(groups))]
            section_id = f"{PREFIX}{section}"
            lines.append(self._cf_line(section_id, labels[section], totals, foldable=bool(members), hl=1))
            for account_id in sorted(members, key=lambda a: names.get(a, "")):
                lines.append(self._cf_line(f"{section_id}/account_id:{account_id}", names.get(account_id, ""),
                                           members[account_id], parent=section_id, depth=2, kind="account"))
        lines.append(self._cf_line(f"{PREFIX}end", _("Cash and cash equivalents, closing balance"), end, hl=0))
        warnings = []
        if by_section.get("unclassified"):
            warnings.append({"type": "unclassified", "level": "warning", "message": _(
                "Some cash movements are not classified. Add the Operating, Investing or Financing tag "
                "to the counterpart accounts to classify them.")})
        for gi, g in enumerate(groups):
            moved = sum(sum(v[gi] for v in members.values()) for members in by_section.values())
            if not comp.is_zero(begin[gi] + moved - end[gi]):
                warnings.append({"type": "cash_control", "level": "danger", "message": _(
                    "Cash at beginning plus cash movements differs from cash at end by %(amount)s (%(period)s).",
                    amount=format_amount(self.env, begin[gi] + moved - end[gi], comp.currency), period=g["label"])})
        return {"columns": columns, "lines": lines, "warnings": warnings}

    @staticmethod
    def _cf_line(line_id, name, values, parent=None, depth=1, kind="group", foldable=False, hl=1):
        return {"id": line_id, "parent": parent, "name": name, "depth": depth, "hl": hl, "kind": kind,
                "v": list(values), "fl": {}, "audit": [True] * len(values),
                "foldable": foldable}

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        group = column.get("group")
        if not group or not line_id:
            return None
        if line_id == f"{PREFIX}begin":
            return comp.base_domain(None, group["date_from"] - dates.ONE_DAY) & self._cf_cash_domain()
        if line_id == f"{PREFIX}end":
            return comp.base_domain(None, group["date_to"]) & self._cf_cash_domain()
        section = line_id.removeprefix(PREFIX).split("/")[0]
        if "/account_id:" in line_id:
            account_ids = [int(line_id.rsplit(":", 1)[1])]
        elif section in SECTIONS:
            # every counterpart account classified in this section (BR-CF-02)
            flows = self._cf_flows(comp, group)
            accounts = self.env["account.account"].sudo().browse(list(flows))  # sudo: tags and types only
            tag_sections = self._cf_tag_ids()
            account_ids = [
                a.id for a in accounts
                if (next((tag_sections[t] for t in a.tag_ids.ids if t in tag_sections), None)
                    or TYPE_SECTION.get(a.account_type, "unclassified")) == section
            ]
        else:
            return None
        cash_moves = comp.aml_query(comp.base_domain(group["date_from"], group["date_to"]) & self._cf_cash_domain())
        move_ids = [row[0] for row in self.env.execute_query(
            cash_moves.select(SQL("DISTINCT %s", SQL.identifier(cash_moves.table._alias, "move_id"))))]
        return (comp.base_domain(group["date_from"], group["date_to"]) & Domain("account_id", "in", account_ids)
                & Domain("move_id", "in", move_ids))
