# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


LICENSE_FEE_ABOLISHED_FROM = 2026

class LicenseFee(models.Model):
    _name = 'l10n_vn_tax_compliance.license_fee'
    _description = 'Annual Business License Fee'

    name = fields.Char('Fee name', required=True)
    year = fields.Integer('Year', required=True)
    amount = fields.Float('Amount (VND)', required=True, digits=(10, 2))
    company_id = fields.Many2one('res.company', string='Company', required=True, default=lambda self: self.env.company)
    due_date = fields.Date('Due date')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('paid', 'Paid'),
    ], default='draft')

    def action_mark_paid(self):
        """Mark the license fee as paid."""
        self.ensure_one()
        if self.state != 'draft':
            return
        self.state = 'paid'

    @api.constrains('year')
    def _check_year_not_abolished(self):
        """Lệ phí môn bài bãi bỏ từ 01/01/2026 (NQ 198/2025/QH15 Đ10): only earlier years can be recorded."""
        for fee in self:
            if fee.year >= LICENSE_FEE_ABOLISHED_FROM:
                raise ValidationError(_("The business license fee was abolished from %(year)s.", year=LICENSE_FEE_ABOLISHED_FROM))
