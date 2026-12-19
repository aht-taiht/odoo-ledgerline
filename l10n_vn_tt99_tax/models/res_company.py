# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = "res.company"

    # Law 67/2025/QH15 art. 10 and Decree 320/2025 art. 11: 15% / 17% by the revenue of the previous tax period, 20%
    # otherwise. The bands do not fit every company (a new company uses its expected revenue, a subsidiary or a related
    # company may be excluded, incentives give other rates): the company may set the rate itself.
    ledgerline_vn_cit_rate_mode = fields.Selection(
        [("revenue", "By the revenue of the previous year"), ("fixed", "Rate set by the company")],
        string="Corporate income tax rate", default="revenue", required=True)
    ledgerline_vn_cit_rate = fields.Float(string="Corporate income tax rate (%)", default=20.0)

    @api.constrains("ledgerline_vn_cit_rate_mode", "ledgerline_vn_cit_rate")
    def _check_ledgerline_vn_cit_rate(self):
        for company in self:
            if company.ledgerline_vn_cit_rate_mode == "fixed" and not 0 <= company.ledgerline_vn_cit_rate <= 100:
                raise ValidationError(self.env._("The corporate income tax rate is a percentage between 0 and 100."))
