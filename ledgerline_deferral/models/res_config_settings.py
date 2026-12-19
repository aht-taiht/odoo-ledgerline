# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    group_ledgerline_deferral = fields.Boolean(
        "Deferrals", implied_group="ledgerline_deferral.group_ledgerline_deferral",
        help="Spread bill and invoice lines over the periods they cover.")

    ledgerline_deferral_expense_journal_id = fields.Many2one(
        related="company_id.ledgerline_deferral_expense_journal_id", readonly=False)
    ledgerline_deferral_expense_account_id = fields.Many2one(
        related="company_id.ledgerline_deferral_expense_account_id", readonly=False)
    ledgerline_deferral_expense_mode = fields.Selection(
        related="company_id.ledgerline_deferral_expense_mode", readonly=False)
    ledgerline_deferral_expense_method = fields.Selection(
        related="company_id.ledgerline_deferral_expense_method", readonly=False)
    ledgerline_deferral_expense_periodicity = fields.Selection(
        related="company_id.ledgerline_deferral_expense_periodicity", readonly=False)

    ledgerline_deferral_revenue_journal_id = fields.Many2one(
        related="company_id.ledgerline_deferral_revenue_journal_id", readonly=False)
    ledgerline_deferral_revenue_account_id = fields.Many2one(
        related="company_id.ledgerline_deferral_revenue_account_id", readonly=False)
    ledgerline_deferral_revenue_mode = fields.Selection(
        related="company_id.ledgerline_deferral_revenue_mode", readonly=False)
    ledgerline_deferral_revenue_method = fields.Selection(
        related="company_id.ledgerline_deferral_revenue_method", readonly=False)
    ledgerline_deferral_revenue_periodicity = fields.Selection(
        related="company_id.ledgerline_deferral_revenue_periodicity", readonly=False)

    ledgerline_deferral_future_posting = fields.Selection(
        related="company_id.ledgerline_deferral_future_posting", readonly=False)
