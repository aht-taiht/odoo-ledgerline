# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Start of the year: the undistributed profit of the previous years goes from 4212 to 4211.

Appendix II of Circular 99/2025/TT-BTC, account 421, 3.e: Debit 4212 / Credit 4211 for a profit, Debit 4211 /
Credit 4212 for a loss. B01-DN shows 4211 on line 420a and 4212 on line 420b.
"""
from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools.misc import format_date

from ..closing import PROFIT_CODE, account_by_code

PREVIOUS_YEARS_CODE = "4211"


class VnRetainedTransferWizard(models.TransientModel):
    _name = "l10n_vn_tt99.retained.transfer.wizard"
    _description = "Profit of Previous Years to 4211"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    journal_id = fields.Many2one(
        "account.journal", string="Journal", required=True, check_company=True,
        domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
        default=lambda self: self.env["account.journal"].search(
            [("type", "=", "general"), ("company_id", "=", self.env.company.id)], limit=1),
    )
    date = fields.Date(required=True, default=lambda self: self._default_date(),
                       help="Usually the first day of the fiscal year.")
    amount = fields.Monetary(
        string="Profit to move", compute="_compute_amount", currency_field="currency_id",
        help="Undistributed profit of the previous years still on 4212 (negative: a loss).")

    @api.model
    def _default_date(self):
        return self.env.company.compute_fiscalyear_dates(fields.Date.context_today(self))["date_from"]

    def _year_start(self):
        return self.company_id.compute_fiscalyear_dates(self.date)["date_from"]

    def _sum(self, code, domain):
        account = account_by_code(self.env, self.company_id, code)
        if not account:
            return 0.0
        groups = self.env["account.move.line"]._read_group(
            Domain("company_id", "child_of", self.company_id.id) & Domain("parent_state", "=", "posted")
            & Domain("account_id", "=", account.id) & domain, aggregates=["balance:sum"])
        return groups[0][0] if groups else 0.0

    @api.depends("company_id", "date")
    def _compute_amount(self):
        for wizard in self:
            if not (wizard.company_id and wizard.date):
                wizard.amount = 0.0
                continue
            year_start = wizard._year_start()
            previous_years = account_by_code(self.env, wizard.company_id, PREVIOUS_YEARS_CODE)
            # 4212 at the end of the previous year, less what was already moved to 4211 since the start of this one
            carried = wizard._sum(PROFIT_CODE, Domain("date", "<", year_start))
            moved = wizard._sum(PROFIT_CODE, Domain("date", ">=", year_start) & Domain("date", "<=", wizard.date)
                                & Domain("move_id.line_ids.account_id", "=", previous_years.id)) if previous_years else 0.0
            wizard.amount = -(carried + moved)

    def action_transfer(self):
        """Post the transfer and open it."""
        self.ensure_one()
        _ = self.env._
        company = self.company_id
        accounts = {code: account_by_code(self.env, company, code) for code in (PROFIT_CODE, PREVIOUS_YEARS_CODE)}
        missing = [code for code, account in accounts.items() if not account]
        if missing:
            raise UserError(_("Account %(codes)s is not in the chart of accounts of %(company)s.",
                              codes=", ".join(missing), company=company.name))
        amount = self.amount
        if company.currency_id.is_zero(amount):
            raise UserError(_("Nothing to move: account 4212 holds no result of the previous years."))
        locks = company._get_lock_date_violations(
            self.date, fiscalyear=True, sale=False, purchase=False, tax=False, hard=True)
        if locks:
            raise UserError(_("The transfer is dated %(date)s, which is locked (%(locks)s). "
                              "Ask an accounting advisor for a lock exception or choose another date.",
                              date=format_date(self.env, self.date),
                              locks=self.env["res.company"]._format_lock_dates(locks)))
        name = _("Profit of previous years to 4211") if amount > 0 else _("Loss of previous years to 4211")
        move = self.env["account.move"].with_company(company).create({
            "move_type": "entry",
            "journal_id": self.journal_id.id,
            "date": self.date,
            "ref": name,
            "line_ids": [
                Command.create({"account_id": accounts[PROFIT_CODE].id, "name": name,
                                "debit": max(amount, 0.0), "credit": max(-amount, 0.0)}),
                Command.create({"account_id": accounts[PREVIOUS_YEARS_CODE].id, "name": name,
                                "debit": max(-amount, 0.0), "credit": max(amount, 0.0)}),
            ],
        })
        move.action_post()
        return {
            "type": "ir.actions.act_window", "res_model": "account.move", "res_id": move.id,
            "view_mode": "form", "views": [(False, "form")], "target": "current",
        }
