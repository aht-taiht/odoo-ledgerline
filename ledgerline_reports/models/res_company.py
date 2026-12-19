# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = "res.company"

    ledgerline_cache_enabled = fields.Boolean(
        string="Reuse computed report figures",
        default=True,
        help="Reopening a report while the ledger has not changed shows the figures computed earlier, "
             "with the time they were computed.",
    )
    ledgerline_tax_periodicity = fields.Selection(
        [("monthly", "Monthly"), ("quarterly", "Quarterly")],
        string="Tax return periodicity",
        default="monthly",
        required=True,
        help="Used by reports that open on the current or previous tax return period.",
    )
    ledgerline_export_threshold = fields.Integer(
        string="Background export from (rows)", default=5000,
        help="Exports with more rows run in the background; smaller ones download immediately.")
    ledgerline_pdf_max_rows = fields.Integer(
        string="PDF limit (rows)", default=10000,
        help="Longer reports can be exported as XLSX or CSV only.")
    ledgerline_export_retention_days = fields.Integer(
        string="Keep export files (days)", default=7,
        help="Export files are deleted after this number of days.")
    ledgerline_export_concurrency = fields.Integer(
        string="Exports running at the same time", default=2,
        help="Maximum number of background exports running at once for this company.")
    ledgerline_aging_basis = fields.Selection(
        [("due_date", "Due date"), ("invoice_date", "Invoice date")],
        string="Aging based on", default="due_date", required=True)
    ledgerline_aging_interval = fields.Integer(string="Aging period length (days)", default=30)
    ledgerline_aging_periods = fields.Integer(string="Aging periods", default=4)

    @api.constrains("ledgerline_export_threshold", "ledgerline_pdf_max_rows", "ledgerline_export_retention_days",
                    "ledgerline_export_concurrency", "ledgerline_aging_interval", "ledgerline_aging_periods")
    def _check_ledgerline_settings(self):
        for company in self:
            if company.ledgerline_export_threshold <= 0 or company.ledgerline_pdf_max_rows <= 0:
                raise ValidationError(self.env._("Export limits must be greater than 0."))
            if not 1 <= company.ledgerline_export_retention_days <= 365:
                raise ValidationError(self.env._("Export files can be kept between 1 and 365 days."))
            if not 1 <= company.ledgerline_export_concurrency <= 10:
                raise ValidationError(self.env._("Between 1 and 10 exports can run at the same time."))
            if not 1 <= company.ledgerline_aging_interval <= 365 or not 1 <= company.ledgerline_aging_periods <= 12:
                raise ValidationError(self.env._("Aging periods: 1 to 12 periods of 1 to 365 days."))
