# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import models

LEDGER_ACCOUNT_FIELDS = {"code", "account_type", "tag_ids", "reconcile", "company_ids"}


class AccountAccount(models.Model):
    _inherit = "account.account"

    def write(self, vals):
        res = super().write(vals)
        if LEDGER_ACCOUNT_FIELDS.intersection(vals):
            self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(self.company_ids.ids)
        return res
