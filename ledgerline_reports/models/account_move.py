# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import models

LEDGER_MOVE_FIELDS = {"date", "journal_id", "state", "company_id"}


class AccountMove(models.Model):
    _inherit = "account.move"

    def _ledgerline_mark_changed(self, moves=None):
        moves = self if moves is None else moves
        self.env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(moves.company_id.ids)

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        self._ledgerline_mark_changed(posted)
        return posted

    def button_draft(self):
        self._ledgerline_mark_changed(self.filtered(lambda m: m.state == "posted"))
        return super().button_draft()

    def button_cancel(self):
        self._ledgerline_mark_changed(self.filtered(lambda m: m.state == "posted"))
        return super().button_cancel()

    def unlink(self):
        self._ledgerline_mark_changed(self.filtered(lambda m: m.state == "posted"))
        return super().unlink()

    def write(self, vals):
        if LEDGER_MOVE_FIELDS.intersection(vals):
            self._ledgerline_mark_changed(self.filtered(lambda m: m.state == "posted"))
        res = super().write(vals)
        if LEDGER_MOVE_FIELDS.intersection(vals):
            self._ledgerline_mark_changed(self.filtered(lambda m: m.state == "posted"))
        return res
