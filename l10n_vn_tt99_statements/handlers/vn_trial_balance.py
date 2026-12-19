# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Trial balance of accounts — Bảng cân đối tài khoản (BR-VN-07).

The Ledgerline trial balance with the account tree on three characters and, for the dual-side accounts
of the company settings (131, 331, 1388...), both sides shown per partner instead of one net balance.
"""
from collections import defaultdict

from odoo import models
from odoo.addons.ledgerline_reports.engine import dates
from odoo.addons.ledgerline_reports.handlers.general_ledger import carries_balance

SPLIT = "split"
NET = "net"


class LedgerlineHandlerVnTrialBalance(models.AbstractModel):
    _name = "ledgerline.handler.vn.trial.balance"
    _inherit = ["ledgerline.handler.trial.balance", "ledgerline.handler.vn.base"]
    _description = "Vietnam Trial Balance of Accounts Handler"

    # ------------------------------------------------------------------ #
    # Option: dual-side accounts split by partner
    # ------------------------------------------------------------------ #
    def _ledgerline_option_specs(self, report):
        return {"dual_side": SPLIT}

    def _ledgerline_clean_extra(self, report, extra):
        return {"dual_side": extra.get("dual_side") if extra.get("dual_side") in (SPLIT, NET) else SPLIT}

    def _ledgerline_option_choices(self, report):
        _ = self.env._
        return {"dual_side": [(SPLIT, _("Dual-side accounts: by partner")), (NET, _("Dual-side accounts: net balance"))]}

    def _ledgerline_tb_balance_split(self, comp, periods, per_account):
        if comp.options.extra_dict().get("dual_side", SPLIT) != SPLIT:
            return {}
        prefixes = comp.company._ledgerline_vn_dual_side_list()
        account_ids = self._vn_account_ids(comp, prefixes) & set(per_account) if prefixes else set()
        if not account_ids:
            return {}
        earliest, latest = periods[0]["date_from"], periods[-1]["date_to"]
        opening = (None, earliest - dates.ONE_DAY)
        ending = (None, latest)
        from odoo.fields import Domain

        rows, segments = comp.account_segments(
            [opening, ending], groupby=("partner_id",), domain=Domain("account_id", "in", sorted(account_ids)))
        accounts = self.env["account.account"].sudo().with_context(active_test=False).browse(  # sudo: names/codes only
            sorted(account_ids))
        carries = {a.id: carries_balance(a.account_type) for a in accounts}
        sides = defaultdict(lambda: {"opening": [0.0, 0.0], "ending": [0.0, 0.0]})
        for (_company, account_id, _group), segs in rows.items():
            if not carries.get(account_id):
                continue  # income and expense accounts are not split
            for name, interval in (("opening", opening), ("ending", ending)):
                balance = comp.round(sum(segs.get(s, [0.0])[0] for s in segments.segments(interval)))
                sides[account_id][name][0 if balance > 0 else 1] += abs(balance)
        return {account_id: {k: tuple(v) for k, v in value.items()} for account_id, value in sides.items()}

    # ------------------------------------------------------------------ #
    # Statutory print (landscape, 8 numeric columns)
    # ------------------------------------------------------------------ #
    def _vn_statutory_form(self, source):
        _ = self.env._
        return {
            "title": _("TRIAL BALANCE OF ACCOUNTS"),
            "short_name": _("Trial balance of accounts"),
            "period": "range",
            "landscape": True,
        }

    def _vn_statutory_table(self, source, form):
        columns = [{"label": c["label"], "group": c["group_label"], "numeric": True} for c in source.columns]
        return columns, self._vn_table_rows(source), [str(i + 1) for i in range(len(columns))]
