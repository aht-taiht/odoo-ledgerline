# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Trial Balance (BR-TB-01..04, `05` §3.1.11).

Same single scan as the General Ledger, with one segment run per compared
period: Opening (net, at the start of the earliest period), Debit/Credit of
each period (chronological), Ending (net, at the end of the latest period).
"Undistributed Profits/Losses" carries the income/expense balances of previous
fiscal years so that Opening and Ending Debit = Credit.
"""
from collections import defaultdict

from odoo import models
from odoo.fields import Domain

from ..engine import dates
from .general_ledger import carries_balance

LINE_PREFIX = "H:tb/account_id:"
PREFIX_LINE = "H:tb/prefix:"
UNDISTRIBUTED = "H:tb/undistributed"
HIERARCHY_DEPTH = 3


class LedgerlineHandlerTrialBalance(models.AbstractModel):
    _name = "ledgerline.handler.trial.balance"
    _inherit = "ledgerline.report.handler"
    _description = "Trial Balance Handler"

    def _ledgerline_periods(self, comp):
        """Column groups sorted chronologically (oldest first)."""
        return sorted(comp.column_groups, key=lambda g: g["date_from"])

    def _ledgerline_columns_spec(self, comp):
        periods = self._ledgerline_periods(comp)
        first, last = periods[0], periods[-1]
        opening_label = self.env._("Opening")
        ending_label = self.env._("Ending")
        columns = [
            self._col("opening", "opening_debit", self.env._("Debit"), opening_label, first),
            self._col("opening", "opening_credit", self.env._("Credit"), opening_label, first),
        ]
        for group in periods:
            columns.append(self._col(group["key"], "debit", self.env._("Debit"), group["label"], group))
            columns.append(self._col(group["key"], "credit", self.env._("Credit"), group["label"], group))
        columns += [
            self._col("ending", "ending_debit", self.env._("Debit"), ending_label, last),
            self._col("ending", "ending_credit", self.env._("Credit"), ending_label, last),
        ]
        return columns

    @staticmethod
    def _col(group_key, label, name, group_label, group):
        return {
            "key": f"{group_key}:{label}",
            "label": name,
            "group_key": group_key,
            "group_label": group_label,
            "expression_label": label,
            "figure_type": "monetary",
            "blank_if_zero": True,
            "sortable": True,
            "period_key": group["key"],
        }

    def _ledgerline_compute(self, report, comp):
        periods = self._ledgerline_periods(comp)
        earliest, latest = periods[0]["date_from"], periods[-1]["date_to"]
        fy_open = comp.fiscal_year(earliest)[0]
        fy_close = comp.fiscal_year(latest)[0]
        before_open_fy = (None, fy_open - dates.ONE_DAY)
        open_fy_to_start = (fy_open, earliest - dates.ONE_DAY)
        before_close_fy = (None, fy_close - dates.ONE_DAY)
        close_fy_to_end = (fy_close, latest)
        to_end = (None, latest)
        period_intervals = [(g["date_from"], g["date_to"]) for g in periods]
        intervals = [before_open_fy, open_fy_to_start, before_close_fy, close_fy_to_end, to_end, *period_intervals]
        rows, segments = comp.account_segments(intervals)

        account_ids = {account_id for (_c, account_id, _g) in rows}
        accounts = self.env["account.account"].with_company(comp.company).with_context(active_test=False)
        accounts = accounts.browse(list(account_ids)).sudo()  # sudo: names/codes/types only
        info = {acc.id: (acc.code or "", acc.name or "", acc.account_type) for acc in accounts}

        def seg_sum(segs, interval, position=0):
            return sum(segs.get(s, [0.0, 0.0, 0.0, 0])[position] for s in segments.segments(interval))

        per_account = {}
        undistributed_open = undistributed_close = 0.0
        for (_company, account_id, _gkey), segs in rows.items():
            code, name, acc_type = info.get(account_id, ("", "", False))
            entry = per_account.setdefault(account_id, {"opening": 0.0, "ending": 0.0, "periods": defaultdict(lambda: [0.0, 0.0])})
            if carries_balance(acc_type):
                entry["opening"] += seg_sum(segs, before_open_fy) + seg_sum(segs, open_fy_to_start)
                entry["ending"] += seg_sum(segs, to_end)
            else:
                entry["opening"] += seg_sum(segs, open_fy_to_start)
                entry["ending"] += seg_sum(segs, close_fy_to_end)
                undistributed_open += seg_sum(segs, before_open_fy)
                undistributed_close += seg_sum(segs, before_close_fy)
            for group in periods:
                interval = (group["date_from"], group["date_to"])
                entry["periods"][group["key"]][0] += seg_sum(segs, interval, 1)
                entry["periods"][group["key"]][1] += seg_sum(segs, interval, 2)

        columns = self._ledgerline_columns_spec(comp)
        splits = self._ledgerline_tb_balance_split(comp, periods, per_account) or {}

        def values(opening, period_values, ending, split=None):
            opening = comp.round(opening)
            ending = comp.round(ending)
            vals = [opening if opening > 0 else 0.0, -opening if opening < 0 else 0.0]
            if split and "opening" in split:
                vals = [comp.round(split["opening"][0]), comp.round(split["opening"][1])]
            for group in periods:
                debit, credit = period_values.get(group["key"], (0.0, 0.0))
                vals += [debit, credit]
            vals += [ending if ending > 0 else 0.0, -ending if ending < 0 else 0.0]
            if split and "ending" in split:
                vals[-2:] = [comp.round(split["ending"][0]), comp.round(split["ending"][1])]
            return vals

        account_lines = []
        for account_id, entry in per_account.items():
            vals = values(entry["opening"], entry["periods"], entry["ending"], splits.get(account_id))
            if all(comp.is_zero(v) for v in vals):
                continue
            code, name, _type = info.get(account_id, ("", "", False))
            account_lines.append({
                "id": f"{LINE_PREFIX}{account_id}",
                "parent": None,
                "name": f"{code} {name}".strip(),
                "code": code,
                "depth": 1,
                "hl": 1,
                "kind": "account",
                "v": vals,
                "fl": {},
                "audit": [True] * len(vals),
                "foldable": False,
                "res_id": account_id,
            })
        account_lines.sort(key=lambda line: line["code"])

        lines = self._ledgerline_hierarchy(account_lines, len(columns)) if comp.options.hierarchy else list(account_lines)
        undistributed_vals = values(undistributed_open, {}, undistributed_close)
        if not all(comp.is_zero(v) for v in undistributed_vals):
            lines.append({
                "id": UNDISTRIBUTED,
                "parent": None,
                "name": self.env._("Undistributed Profits/Losses"),
                "depth": 1,
                "hl": 1,
                "kind": "undistributed",
                "v": undistributed_vals,
                "fl": {},
                "audit": [False] * len(columns),
                "foldable": False,
            })
        totals = [0.0] * len(columns)
        for line in account_lines:
            totals = [t + (v or 0.0) for t, v in zip(totals, line["v"])]
        totals = [t + (v or 0.0) for t, v in zip(totals, undistributed_vals)]
        lines.append({
            "id": "H:tb/total",
            "parent": None,
            "name": self.env._("Total"),
            "depth": 1,
            "hl": 0,
            "kind": "total",
            "v": totals,
            "fl": {},
            "audit": [False] * len(columns),
            "foldable": False,
        })
        return {"columns": columns, "lines": lines, "warnings": []}

    def _ledgerline_tb_balance_split(self, comp, periods, per_account):
        """Hook: ``{account_id: {"opening": (debit, credit), "ending": (debit, credit)}}``.

        Lets a localisation show both sides of an account (e.g. per partner) instead of its net balance.
        """
        return {}

    def _ledgerline_hierarchy(self, account_lines, width):
        """Tree by account code prefix (1, 2, 3 characters) — BR-TB-02."""
        nodes = {}
        order = []

        def node(prefix, parent):
            if prefix not in nodes:
                nodes[prefix] = {
                    "id": f"{PREFIX_LINE}{prefix}",
                    "parent": parent,
                    "name": prefix,
                    "code": prefix,
                    "depth": len(prefix),
                    "hl": len(prefix),
                    "kind": "group",
                    "v": [0.0] * width,
                    "fl": {},
                    "audit": [False] * width,
                    "foldable": True,
                    "children": [],
                }
                if parent:
                    nodes[parent.removeprefix(PREFIX_LINE)]["children"].append(nodes[prefix])
                else:
                    order.append(nodes[prefix])
            return nodes[prefix]

        roots_without_prefix = []
        for line in account_lines:
            code = line["code"] or ""
            parent_id = None
            for length in range(1, HIERARCHY_DEPTH + 1):
                if len(code) <= length:
                    break
                current = node(code[:length], parent_id)
                current["v"] = [a + (b or 0.0) for a, b in zip(current["v"], line["v"])]
                parent_id = current["id"]
            line = dict(line, parent=parent_id, depth=(len(code[:HIERARCHY_DEPTH]) + 1) if parent_id else 1)
            if parent_id:
                nodes[parent_id.removeprefix(PREFIX_LINE)]["children"].append(line)
            else:
                roots_without_prefix.append(line)

        flat = []

        def walk(item):
            children = item.pop("children", None)
            if children is not None:
                item["depth"] = len(item["code"])
            flat.append(item)
            for child in children or []:
                walk(child)

        for root in sorted(order, key=lambda n: n["code"]):
            walk(root)
        for line in flat:
            if line["kind"] == "account" and line["parent"]:
                line["depth"] = nodes[line["parent"].removeprefix(PREFIX_LINE)]["depth"] + 1
        return flat + roots_without_prefix

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        if not line_id or not line_id.startswith(LINE_PREFIX):
            return None
        account_id = int(line_id[len(LINE_PREFIX):])
        group = column["group"]
        label = column["label"]
        account = self.env["account.account"].browse(account_id)
        domain = comp.base_domain() & Domain("account_id", "=", account_id)
        if label in ("debit", "credit"):
            domain &= Domain("date", ">=", group["date_from"]) & Domain("date", "<=", group["date_to"])
            return domain & Domain(label, ">", 0)
        periods = self._ledgerline_periods(comp)
        if label.startswith("opening"):
            start = periods[0]["date_from"]
            domain &= Domain("date", "<", start)
            if not carries_balance(account.account_type):
                domain &= Domain("date", ">=", comp.fiscal_year(start)[0])
            return domain
        if label.startswith("ending"):
            end = periods[-1]["date_to"]
            domain &= Domain("date", "<=", end)
            if not carries_balance(account.account_type):
                domain &= Domain("date", ">=", comp.fiscal_year(end)[0])
            return domain
        return None
