# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class AccountLockException(models.Model):
    """Display helpers only (ADR-B3): no stored field, no change to the locking logic."""

    _inherit = "account.lock_exception"

    ledgerline_applies_to = fields.Char(
        string="For",
        compute="_compute_ledgerline_applies_to",
        help="User the exception applies to, or everyone.",
    )

    @api.depends("user_id")
    def _compute_ledgerline_applies_to(self):
        for exception in self:
            exception.ledgerline_applies_to = exception.user_id.name or self.env._("Everyone")
