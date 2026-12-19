# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date


class LedgerlineDeferralBatch(models.Model):
    _name = "ledgerline.deferral.batch"
    _description = "Period-end Deferral Entry"
    _inherit = ["mail.thread"]
    _order = "date desc, id desc"
    _check_company_auto = True
    _rec_name = "name"

    name = fields.Char(compute="_compute_name", store=True)
    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company,
        ondelete="cascade")
    kind = fields.Selection(
        [("expense", "Deferred Expense"), ("revenue", "Deferred Revenue")],
        required=True, string="Kind")
    date = fields.Date(required=True, index=True)
    date_from = fields.Date()
    move_id = fields.Many2one("account.move", ondelete="restrict", check_company=True)
    reversal_move_id = fields.Many2one("account.move", ondelete="restrict", check_company=True)
    state = fields.Selection(
        [("active", "Active"), ("replaced", "Replaced")],
        required=True, default="active", tracking=True)
    amount_total = fields.Monetary(currency_field="currency_id")
    source_line_count = fields.Integer()
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one(
        "res.users", default=lambda self: self.env.user, ondelete="set null")

    _active_unique = models.UniqueIndex(
        "(company_id, kind, date) WHERE state = 'active'",
        "A period-end deferral entry already exists for this date. Replace it from the report.")

    @api.depends("kind", "date")
    def _compute_name(self):
        for batch in self:
            if not batch.date:
                batch.name = self.env._("Period-end deferral")
                continue
            label = self.env._("Deferred expenses") if batch.kind == "expense" else self.env._("Deferred revenue")
            batch.name = f"{label} · {format_date(self.env, batch.date)}"

    @api.ondelete(at_uninstall=False)
    def _unlink_except_active(self):
        if any(batch.state == "active" for batch in self):
            raise UserError(self.env._(
                "An active period-end deferral entry cannot be deleted. Replace it from the report."))
