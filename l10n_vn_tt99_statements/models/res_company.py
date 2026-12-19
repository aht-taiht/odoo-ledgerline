# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

DEFAULT_DUAL_SIDE_PREFIXES = "131,331,1388,3388,141,334,136,336"


class ResCompany(models.Model):
    _inherit = "res.company"

    ledgerline_vn_preparer = fields.Char(string="Prepared by", help="Name printed under the preparer signature of the Vietnamese statements.")
    ledgerline_vn_chief_accountant = fields.Char(string="Chief accountant", help="Name printed under the chief accountant signature.")
    ledgerline_vn_director = fields.Char(string="Director", help="Name printed under the director signature.")
    ledgerline_vn_dual_side_prefixes = fields.Char(
        string="Dual-side accounts", default=DEFAULT_DUAL_SIDE_PREFIXES,
        help="Account prefixes that can carry a debit or a credit balance depending on the partner "
             "(receivables, payables, advances...). The trial balance of accounts shows both sides per partner.")
    ledgerline_vn_borrowing_tag_id = fields.Many2one(
        "account.account.tag", string="Borrowing cost accounts tag", ondelete="set null",
        domain=[("applicability", "=", "accounts")],
        help="Accounts with this tag make up 'Of which: borrowing costs' (code 24) of the income statement B02-DN.")
    # Appendix IV of TT99: code 111 is the cash that is not restricted; restricted cash goes to 165 (twelve months
    # or less) or 274 (more). Whether cash is restricted is a fact of the company: it tags the accounts.
    ledgerline_vn_restricted_cash_short_tag_id = fields.Many2one(
        "account.account.tag", string="Restricted cash accounts tag (short term)", ondelete="set null",
        domain=[("applicability", "=", "accounts")],
        help="Cash accounts with this tag are left out of cash (code 111) and shown as other short-term assets (165).")
    ledgerline_vn_restricted_cash_long_tag_id = fields.Many2one(
        "account.account.tag", string="Restricted cash accounts tag (long term)", ondelete="set null",
        domain=[("applicability", "=", "accounts")],
        help="Cash accounts with this tag are left out of cash (code 111) and shown as other long-term assets (274).")

    ledgerline_vn_policy_method = fields.Char(
        string="Inventory accounting system", help="Printed in the notes to the financial statements (B09-DN), e.g. perpetual.")
    ledgerline_vn_policy_inventory = fields.Char(
        string="Inventory valuation method", help="Printed in the notes to the financial statements (B09-DN), e.g. weighted average.")
    ledgerline_vn_policy_depreciation = fields.Char(
        string="Depreciation method", help="Printed in the notes to the financial statements (B09-DN), e.g. straight line.")

    @api.constrains("ledgerline_vn_dual_side_prefixes")
    def _check_ledgerline_vn_dual_side_prefixes(self):
        for company in self:
            value = company.ledgerline_vn_dual_side_prefixes
            if value and not re.match(r"^[0-9]+(,[0-9]+)*$", value):
                raise ValidationError(self.env._("Dual-side accounts: digits separated by commas, e.g. 131,331."))

    def _ledgerline_vn_dual_side_list(self):
        self.ensure_one()
        return tuple(p for p in (self.ledgerline_vn_dual_side_prefixes or "").split(",") if p)
