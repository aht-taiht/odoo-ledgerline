# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LedgerlineAutomatchError(models.Model):
    _name = "ledgerline.automatch.error"
    _description = "Auto-match Error"
    _order = "id desc"

    run_id = fields.Many2one("ledgerline.automatch.run", string="Run", required=True, index=True, ondelete="cascade")
    st_line_id = fields.Many2one(
        "account.bank.statement.line", string="Transaction", required=True, index=True, ondelete="cascade",
    )
    company_id = fields.Many2one(related="run_id.company_id", store=True, index=True)
    journal_id = fields.Many2one(related="st_line_id.journal_id", store=True, index=True)
    date = fields.Date(related="st_line_id.date")
    payment_ref = fields.Char(related="st_line_id.payment_ref", string="Label")
    amount = fields.Monetary(related="st_line_id.amount", currency_field="currency_id")
    currency_id = fields.Many2one(related="st_line_id.currency_id")
    message = fields.Text(required=True)
    resolved = fields.Boolean(compute="_compute_resolved", help="The transaction has been reconciled since.")

    def _compute_resolved(self):
        for error in self:
            error.resolved = error.st_line_id.is_reconciled
