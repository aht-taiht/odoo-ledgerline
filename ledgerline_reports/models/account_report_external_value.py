# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class AccountReportExternalValue(models.Model):
    _inherit = "account.report.external.value"

    @api.model_create_multi
    def create(self, vals_list):
        values = super().create(vals_list)
        self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(values.company_id.ids)
        return values

    def write(self, vals):
        companies = set(self.company_id.ids)
        res = super().write(vals)
        self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(companies | set(self.company_id.ids))
        return res

    def unlink(self):
        self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(self.company_id.ids)
        return super().unlink()
