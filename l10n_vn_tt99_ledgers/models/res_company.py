# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    # Appendix III of TT99: form S31-DN has a debit and a credit balance column; the structure of the detail books
    # is not mandatory, so a company may keep one signed column instead.
    ledgerline_vn_partner_balance_split = fields.Boolean(
        string="Partner ledgers: balance in debit and credit columns", default=True)
