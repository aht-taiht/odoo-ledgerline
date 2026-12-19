# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ledgerline_cache_enabled = fields.Boolean(related="company_id.ledgerline_cache_enabled", readonly=False)
    ledgerline_tax_periodicity = fields.Selection(related="company_id.ledgerline_tax_periodicity", readonly=False)
    ledgerline_export_threshold = fields.Integer(related="company_id.ledgerline_export_threshold", readonly=False)
    ledgerline_pdf_max_rows = fields.Integer(related="company_id.ledgerline_pdf_max_rows", readonly=False)
    ledgerline_export_retention_days = fields.Integer(related="company_id.ledgerline_export_retention_days", readonly=False)
    ledgerline_export_concurrency = fields.Integer(related="company_id.ledgerline_export_concurrency", readonly=False)
    ledgerline_aging_basis = fields.Selection(related="company_id.ledgerline_aging_basis", readonly=False)
    ledgerline_aging_interval = fields.Integer(related="company_id.ledgerline_aging_interval", readonly=False)
    ledgerline_aging_periods = fields.Integer(related="company_id.ledgerline_aging_periods", readonly=False)
