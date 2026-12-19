# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

# Codes of the cash flow statement (B03-DN) a counterpart account can be mapped to.
CASH_FLOW_CODES = (
    "01", "02", "03", "04", "05", "06", "07",
    "21", "22", "23", "24", "25", "26", "27",
    "31", "32", "33", "34", "35", "36",
    "61",
)
PREFIX_RE = re.compile(r"^[0-9]+$")
PREFIX_LIST_RE = re.compile(r"^[0-9]+(,[0-9]+)*$")


class LedgerlineVnCashflowMap(models.Model):
    _name = "ledgerline.vn.cashflow.map"
    _description = "Vietnam Cash Flow Mapping"
    _order = "sequence, id"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(
        "res.company", string="Company", index=True, ondelete="cascade",
        help="Leave empty for a rule that applies to every company. A rule of the company comes before a shared rule.")
    account_prefix = fields.Char(
        string="Counterpart account prefix", required=True,
        help="Cash movements whose other side is booked on accounts starting with these digits, e.g. 511.")
    exclude_prefixes = fields.Char(
        string="Except prefixes", help="Comma separated prefixes left out of this rule, e.g. 12811,12881.")
    direction = fields.Selection(
        [("in", "Cash in"), ("out", "Cash out"), ("both", "Both")], required=True, default="both",
        help="Cash in: money received (the counterpart is credited). Cash out: money paid.")
    journal_id = fields.Many2one(
        "account.journal", string="Journal", check_company=True, ondelete="cascade",
        help="Only entries of this journal, to tell apart movements booked on the same account.")
    account_tag_id = fields.Many2one(
        "account.account.tag", string="Account tag", ondelete="cascade", domain=[("applicability", "=", "accounts")],
        help="Only counterpart accounts carrying this tag, e.g. to tell fixed asset purchases from other supplier payments.")
    line_code = fields.Char(
        string="Cash flow code", required=True,
        help="Code of the line of the cash flow statement B03-DN (01 to 07, 21 to 27, 31 to 36, or 61).")
    active = fields.Boolean(default=True)

    @api.constrains("account_prefix", "exclude_prefixes", "line_code")
    def _check_mapping_values(self):
        for rule in self:
            if not PREFIX_RE.match(rule.account_prefix or ""):
                raise ValidationError(self.env._("The account prefix must only contain digits, e.g. 511."))
            if rule.exclude_prefixes and not PREFIX_LIST_RE.match(rule.exclude_prefixes):
                raise ValidationError(self.env._("Except prefixes: digits separated by commas, e.g. 12811,12881."))
            if rule.line_code not in CASH_FLOW_CODES:
                raise ValidationError(self.env._(
                    "Unknown cash flow code %(code)s. Use one of: %(codes)s.",
                    code=rule.line_code, codes=", ".join(CASH_FLOW_CODES)))
