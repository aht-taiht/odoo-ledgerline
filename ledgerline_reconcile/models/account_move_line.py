# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command, models
from odoo.exceptions import UserError


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    # Open items with the same amount as a bank transaction (candidates / auto-match): an index
    # lookup instead of scanning every open item (400 ms → ~1 ms on 480,000 open items).
    _ledgerline_open_amount_idx = models.Index("(amount_residual_currency) WHERE reconciled IS NOT TRUE")

    # ------------------------------------------------------------------
    # S-10 Reconcile Items (BC-7, BR-RC-01..02)
    # ------------------------------------------------------------------
    def _ledgerline_check_reconcilable(self):
        """BR-RC-01: only posted, unreconciled items of reconcilable accounts of one company."""
        if not self:
            raise UserError(self.env._("Select the items to reconcile."))
        if len(self.company_id) > 1:
            raise UserError(self.env._("Select items of a single company."))
        if any(line.parent_state != "posted" for line in self):
            raise UserError(self.env._("Only posted journal items can be reconciled."))
        if any(not line.account_id.reconcile for line in self):
            raise UserError(self.env._("Some selected items are on an account that does not allow reconciliation."))
        if any(line.reconciled for line in self):
            raise UserError(self.env._("Some selected items are already reconciled."))
        if len(self) < 2 and not self.currency_id.is_zero(self.amount_residual_currency):
            raise UserError(self.env._("Select at least two items to reconcile."))

    def ledgerline_action_reconcile(self):
        """Reconcile the selected items now when they balance, otherwise open the wizard (S-11)."""
        lines = self.exists()
        lines._ledgerline_check_reconcilable()
        wizard = self.env["ledgerline.reconcile.wizard"].create({"move_line_ids": [Command.set(lines.ids)]})
        if len(lines.account_id) == 1 and wizard.is_balanced:
            lines.reconcile()
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "type": "success",
                    "message": self.env._("%s items reconciled.", len(lines)),
                    "next": {"type": "ir.actions.client", "tag": "soft_reload"},
                },
            }
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Reconcile %s items", len(lines)),
            "res_model": "ledgerline.reconcile.wizard",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }
