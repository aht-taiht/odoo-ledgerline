# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class AccountPartialReconcile(models.Model):
    _inherit = "account.partial.reconcile"

    @api.model_create_multi
    def create(self, vals_list):
        partials = super().create(vals_list)
        self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(partials.company_id.ids)
        return partials

    def unlink(self):
        self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(self.company_id.ids)
        return super().unlink()
