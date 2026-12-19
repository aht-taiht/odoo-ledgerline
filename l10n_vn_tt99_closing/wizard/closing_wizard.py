# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""End-of-period closing entries: income and expense accounts to 911, then the result of 911 to 4212."""
from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date

from ..closing import (
    CLOSING_PREFIXES, DEDUCTION_PREFIX, PROFIT_CODE, PROPERTY_REVENUE, RESULT_CODE, REVENUE_PREFIX, account_by_code,
    accounts_by_prefix, period_balances,
)


class VnClosingWizard(models.TransientModel):
    _name = "l10n_vn_tt99.closing.wizard"
    _description = "Closing Entries to 911"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    journal_id = fields.Many2one(
        "account.journal", string="Journal", required=True, check_company=True,
        domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
        default=lambda self: self.env["account.journal"].search(
            [("type", "=", "general"), ("company_id", "=", self.env.company.id)], limit=1),
    )
    date_from = fields.Date(string="From", required=True, default=lambda self: self._default_date_from())
    date_to = fields.Date(string="To", required=True, default=lambda self: self._default_date_from() + relativedelta(day=31))
    line_ids = fields.One2many(
        "l10n_vn_tt99.closing.wizard.line", "wizard_id", string="Accounts to close",
        compute="_compute_line_ids", store=True, readonly=True,
    )
    result = fields.Monetary(
        string="Result of the period", compute="_compute_result", currency_field="currency_id",
        help="Profit (positive) or loss (negative) that goes to account 4212.",
    )
    draft_count = fields.Integer(string="Draft entries", compute="_compute_draft_count")

    @api.model
    def _default_date_from(self):
        return fields.Date.context_today(self).replace(day=1) - relativedelta(months=1)

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from > wizard.date_to:
                raise ValidationError(self.env._("The period must end after it starts."))

    # ------------------------------------------------------------------
    def _balances(self):
        """``{account: debit - credit}`` of the accounts closed to 911 in the period."""
        self.ensure_one()
        if not (self.company_id and self.date_from and self.date_to):
            return {}
        accounts = accounts_by_prefix(self.env, self.company_id, CLOSING_PREFIXES)
        return period_balances(self.env, self.company_id, accounts, self.date_from, self.date_to)

    def _result_balance(self):
        """``debit - credit`` left on 911 once the accounts of the lines are closed to it (negative = profit)."""
        self.ensure_one()
        on_911 = accounts_by_prefix(self.env, self.company_id, (RESULT_CODE,))
        existing = period_balances(self.env, self.company_id, on_911, self.date_from, self.date_to)
        return sum(existing.values()) + sum(self._balances().values())

    @api.depends("company_id", "date_from", "date_to")
    def _compute_line_ids(self):
        for wizard in self:
            balances = sorted(wizard._balances().items(), key=lambda item: item[0].code)
            wizard.line_ids = [Command.clear()] + [
                Command.create({"account_id": account.id, "balance": balance}) for account, balance in balances]

    @api.depends("company_id", "date_from", "date_to")
    def _compute_result(self):
        for wizard in self:
            wizard.result = -wizard._result_balance() if (wizard.company_id and wizard.date_from and wizard.date_to) else 0.0

    @api.depends("company_id", "date_from", "date_to")
    def _compute_draft_count(self):
        for wizard in self:
            wizard.draft_count = self.env["account.move"].search_count([
                ("company_id", "child_of", wizard.company_id.id), ("state", "=", "draft"),
                ("date", ">=", wizard.date_from), ("date", "<=", wizard.date_to),
            ]) if (wizard.company_id and wizard.date_from and wizard.date_to) else 0

    # ------------------------------------------------------------------
    def action_close(self):
        """Post the closing entry of the period and open it."""
        self.ensure_one()
        _ = self.env._
        company = self.company_id
        accounts = {code: account_by_code(self.env, company, code) for code in (RESULT_CODE, PROFIT_CODE)}
        missing = [code for code, account in accounts.items() if not account]
        if missing:
            raise UserError(_("Account %(codes)s is not in the chart of accounts of %(company)s.",
                              codes=", ".join(missing), company=company.name))
        if not self.line_ids and company.currency_id.is_zero(self.result):
            raise UserError(_("Nothing to close between %(start)s and %(end)s: every income and expense account "
                              "is at zero and 911 holds no result.",
                              start=format_date(self.env, self.date_from), end=format_date(self.env, self.date_to)))
        # Odoo moves an entry posted in a locked period to the next open day instead of refusing it:
        # the closing entries would silently land in the next period.
        locks = company._get_lock_date_violations(
            self.date_to, fiscalyear=True, sale=False, purchase=False, tax=False, hard=True)
        if locks:
            raise UserError(_("The closing entries are dated %(date)s, which is locked (%(locks)s). "
                              "Ask an accounting advisor for a lock exception or choose another period.",
                              date=format_date(self.env, self.date_to),
                              locks=self.env["res.company"]._format_lock_dates(locks)))
        lines = []
        balances = {line.account_id: line.balance for line in self.line_ids}
        deductions = {account: b for account, b in balances.items() if account.code.startswith(DEDUCTION_PREFIX)}
        if deductions:
            # Appendix II of TT99, account 521: the deductions are moved to 511 (Debit 511 / Credit 521) and 911
            # receives the net revenue. They go to the 511 account holding the revenue of sales of the period.
            revenues = {account: b for account, b in balances.items()
                        if account.code.startswith(REVENUE_PREFIX) and not account.code.startswith(PROPERTY_REVENUE)}
            target = min(revenues, key=revenues.get) if revenues else account_by_code(self.env, company, REVENUE_PREFIX)
            if not target:
                raise UserError(_("Account %(codes)s is not in the chart of accounts of %(company)s.",
                                  codes=REVENUE_PREFIX, company=company.name))
            for account, balance in sorted(deductions.items(), key=lambda item: item[0].code):
                name = _("Revenue deductions %(code)s to %(revenue)s", code=account.code, revenue=target.code)
                lines.append(self._entry_line(account, -balance, name))
                lines.append(self._entry_line(target, balance, name))
                balances[target] = balances.get(target, 0.0) + balances.pop(account)
        for account, balance in sorted(balances.items(), key=lambda item: item[0].code):
            if company.currency_id.is_zero(balance):
                continue
            name = _("Closing %(code)s to 911", code=account.code)
            lines.append(self._entry_line(account, -balance, name))
            lines.append(self._entry_line(accounts[RESULT_CODE], balance, name))
        left_on_911 = self._result_balance()    # debit - credit of 911 after the lines above
        if not company.currency_id.is_zero(left_on_911):
            name = _("Result to 4212")
            lines.append(self._entry_line(accounts[RESULT_CODE], -left_on_911, name))
            lines.append(self._entry_line(accounts[PROFIT_CODE], left_on_911, name))
        move = self.env["account.move"].with_company(company).create({
            "move_type": "entry",
            "journal_id": self.journal_id.id,
            "date": self.date_to,
            "ref": _("Closing entries %(start)s - %(end)s",
                     start=format_date(self.env, self.date_from), end=format_date(self.env, self.date_to)),
            "line_ids": [Command.create(values) for values in lines],
        })
        move.action_post()
        return {
            "type": "ir.actions.act_window", "res_model": "account.move", "res_id": move.id,
            "view_mode": "form", "views": [(False, "form")], "target": "current",
        }

    @staticmethod
    def _entry_line(account, amount, name):
        """Journal item moving ``amount`` (debit - credit) on ``account``."""
        return {"account_id": account.id, "name": name,
                "debit": amount if amount > 0 else 0.0, "credit": -amount if amount < 0 else 0.0}


class VnClosingWizardLine(models.TransientModel):
    _name = "l10n_vn_tt99.closing.wizard.line"
    _description = "Account to Close"
    _order = "id"

    wizard_id = fields.Many2one("l10n_vn_tt99.closing.wizard", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="wizard_id.currency_id")
    account_id = fields.Many2one("account.account", string="Account", required=True)
    balance = fields.Monetary(string="Balance to close", currency_field="currency_id",
                              help="Debit minus credit of the period: a credit balance (income) is negative.")
