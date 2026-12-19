# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    ledgerline_automatch_batch_size = fields.Integer(
        string="Auto-match batch size", default=200,
        help="Transactions processed per database transaction during auto-match.",
    )
    ledgerline_automatch_time_budget = fields.Integer(
        string="Auto-match time budget (seconds)", default=600,
        help="An auto-match run stops at a batch boundary after this time and continues on the next run.",
    )
