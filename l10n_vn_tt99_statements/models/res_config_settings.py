# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ledgerline_vn_preparer = fields.Char(related="company_id.ledgerline_vn_preparer", readonly=False)
    ledgerline_vn_chief_accountant = fields.Char(related="company_id.ledgerline_vn_chief_accountant", readonly=False)
    ledgerline_vn_director = fields.Char(related="company_id.ledgerline_vn_director", readonly=False)
    ledgerline_vn_dual_side_prefixes = fields.Char(related="company_id.ledgerline_vn_dual_side_prefixes", readonly=False)
    ledgerline_vn_borrowing_tag_id = fields.Many2one(related="company_id.ledgerline_vn_borrowing_tag_id", readonly=False)
    ledgerline_vn_restricted_cash_short_tag_id = fields.Many2one(
        related="company_id.ledgerline_vn_restricted_cash_short_tag_id", readonly=False)
    ledgerline_vn_restricted_cash_long_tag_id = fields.Many2one(
        related="company_id.ledgerline_vn_restricted_cash_long_tag_id", readonly=False)
    ledgerline_vn_policy_method = fields.Char(related="company_id.ledgerline_vn_policy_method", readonly=False)
    ledgerline_vn_policy_inventory = fields.Char(related="company_id.ledgerline_vn_policy_inventory", readonly=False)
    ledgerline_vn_policy_depreciation = fields.Char(related="company_id.ledgerline_vn_policy_depreciation", readonly=False)

    def action_ledgerline_vn_open_cashflow_map(self):
        return self.env["ir.actions.act_window"]._for_xml_id("l10n_vn_tt99_statements.ledgerline_vn_cashflow_map_action")
