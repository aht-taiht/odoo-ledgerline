# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ledgerline_vn_partner_balance_split = fields.Boolean(
        related="company_id.ledgerline_vn_partner_balance_split", readonly=False)
