# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, models

LEDGER_LINE_FIELDS = frozenset((
    "account_id", "debit", "credit", "balance", "amount_currency", "date", "partner_id",
    "journal_id", "tax_ids", "tax_tag_ids", "analytic_distribution", "date_maturity",
    "parent_state", "company_id", "currency_id", "display_type",
))


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        posted = lines.filtered(lambda l: l.parent_state == "posted")
        if posted:
            self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(posted.company_id.ids)
        return lines

    def write(self, vals):
        if LEDGER_LINE_FIELDS.isdisjoint(vals):
            return super().write(vals)
        before = self.filtered(lambda l: l.parent_state == "posted").company_id.ids
        res = super().write(vals)
        after = self.filtered(lambda l: l.parent_state == "posted").company_id.ids
        if before or after:
            self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(set(before) | set(after))
        return res
