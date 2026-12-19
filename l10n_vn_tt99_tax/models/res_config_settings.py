# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ledgerline_vn_cit_rate_mode = fields.Selection(related="company_id.ledgerline_vn_cit_rate_mode", readonly=False)
    ledgerline_vn_cit_rate = fields.Float(related="company_id.ledgerline_vn_cit_rate", readonly=False)
