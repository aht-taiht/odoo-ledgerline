# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""S-11 Reconcile wizard: Partial / Write-off / Transfer (BC-7, BR-RC-02..05, BR-LK-06)."""
from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from ..services.reconcile_service import lock_labels
from ..services.write_off import lines_with_taxes

PARTNER_ACCOUNT_TYPES = ("asset_receivable", "liability_payable")


class LedgerlineReconcileWizard(models.TransientModel):
    _name = "ledgerline.reconcile.wizard"
    _description = "Reconcile Journal Items"
    _check_company_auto = True

    move_line_ids = fields.Many2many("account.move.line", string="Items", required=True)
    company_id = fields.Many2one("res.company", compute="_compute_company_id", store=True, readonly=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    currency_id = fields.Many2one(
        "res.currency", compute="_compute_amounts", string="Currency",
        help="Currency of the amounts: the foreign currency when every item uses the same one, "
             "otherwise the company currency.")
    debit_total = fields.Monetary(compute="_compute_amounts", currency_field="currency_id", string="Debit selected")
    credit_total = fields.Monetary(compute="_compute_amounts", currency_field="currency_id", string="Credit selected")
    difference = fields.Monetary(compute="_compute_amounts", currency_field="currency_id")
    difference_balance = fields.Monetary(compute="_compute_amounts", currency_field="company_currency_id")
    is_balanced = fields.Boolean(compute="_compute_amounts")
    is_single_account = fields.Boolean(compute="_compute_amounts")
    mode = fields.Selection(
        [("partial", "Partial"), ("write_off", "Write off the difference"), ("transfer", "Transfer to another account")],
        default="partial", required=True)
    account_id = fields.Many2one("account.account", string="Write-off account", check_company=True,
                                 domain="[('account_type', '!=', 'off_balance')]")
    journal_id = fields.Many2one("account.journal", string="Journal", check_company=True,
                                 domain="[('type', '=', 'general')]", compute="_compute_journal_id",
                                 store=True, readonly=False)
    date = fields.Date(compute="_compute_date", store=True, readonly=False)
    label = fields.Char(compute="_compute_label", store=True, readonly=False)
    tax_ids = fields.Many2many("account.tax", string="Taxes", check_company=True)
    analytic_distribution = fields.Json()
    analytic_precision = fields.Integer(default=lambda self: self.env["decimal.precision"].precision_get("Percentage Analytic"))
    transfer_account_id = fields.Many2one("account.account", string="Target account", check_company=True,
                                          domain="[('reconcile', '=', True)]")
    partner_warning = fields.Char(compute="_compute_warnings")
    lock_warning = fields.Char(compute="_compute_warnings")
    account_warning = fields.Char(compute="_compute_warnings")
    primary_label = fields.Char(compute="_compute_primary_label")

    @api.depends("move_line_ids")
    def _compute_company_id(self):
        for wizard in self:
            wizard.company_id = wizard.move_line_ids[:1].company_id or self.env.company

    @api.depends("move_line_ids", "move_line_ids.amount_residual", "move_line_ids.amount_residual_currency")
    def _compute_amounts(self):
        for wizard in self:
            lines = wizard.move_line_ids
            company_currency = wizard.company_id.currency_id
            currencies = lines.currency_id
            foreign = len(currencies) == 1 and currencies != company_currency
            wizard.currency_id = currencies if foreign else company_currency
            field = "amount_residual_currency" if foreign else "amount_residual"
            amounts = lines.mapped(field)
            wizard.debit_total = sum(a for a in amounts if a > 0)
            wizard.credit_total = -sum(a for a in amounts if a < 0)
            wizard.difference = sum(amounts)
            wizard.difference_balance = sum(lines.mapped("amount_residual"))
            wizard.is_balanced = wizard.currency_id.is_zero(wizard.difference) and \
                company_currency.is_zero(wizard.difference_balance)
            wizard.is_single_account = len(lines.account_id) == 1

    @api.depends("company_id")
    def _compute_journal_id(self):
        for wizard in self:
            wizard.journal_id = self.env["account.journal"].search(
                [("type", "=", "general"), ("company_id", "=", wizard.company_id.id)], limit=1)

    @api.depends("move_line_ids.date")
    def _compute_date(self):
        for wizard in self:
            wizard.date = max(wizard.move_line_ids.mapped("date"), default=fields.Date.context_today(wizard))

    @api.depends("difference", "mode")
    def _compute_label(self):
        for wizard in self:
            if not wizard.label:
                wizard.label = self.env._("Write-off: difference of %s", wizard.currency_id.format(abs(wizard.difference)))

    @api.depends("move_line_ids", "date", "journal_id", "account_id", "mode", "tax_ids")
    def _compute_warnings(self):
        for wizard in self:
            lines = wizard.move_line_ids
            partners = lines.filtered(lambda l: l.account_id.account_type in PARTNER_ACCOUNT_TYPES).partner_id
            has_missing = any(not l.partner_id for l in lines if l.account_id.account_type in PARTNER_ACCOUNT_TYPES)
            wizard.partner_warning = self.env._("Selected items belong to different partners.") \
                if len(partners) + (1 if has_missing and partners else 0) > 1 else False
            wizard.lock_warning = wizard._lock_message() if wizard.mode == "write_off" else False
            account = wizard.account_id
            wizard.account_warning = self.env._("Writing off to a receivable or payable account leaves an open item.") \
                if wizard.mode == "write_off" and account.account_type in PARTNER_ACCOUNT_TYPES else False

    @api.depends("mode", "difference", "currency_id")
    def _compute_primary_label(self):
        for wizard in self:
            amount = wizard.currency_id.format(abs(wizard.difference))
            if wizard.mode == "write_off":
                wizard.primary_label = self.env._("Reconcile and write off %s", amount)
            elif wizard.mode == "transfer":
                wizard.primary_label = self.env._("Transfer and reconcile")
            else:
                wizard.primary_label = self.env._("Reconcile partially")

    @api.onchange("move_line_ids")
    def _onchange_mode_default(self):
        for wizard in self:
            if not wizard.is_single_account:
                wizard.mode = "transfer"
            elif wizard.mode == "transfer":
                wizard.mode = "write_off" if not wizard.is_balanced else "partial"

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create(vals_list)
        for wizard in wizards:
            wizard.mode = "transfer" if not wizard.is_single_account else \
                ("write_off" if not wizard.is_balanced else "partial")
        return wizards

    # ------------------------------------------------------------------
    def _lock_message(self, has_tax=None):
        """BR-RC-03 / BR-LK-06: the write-off date must be after every lock date of the user."""
        self.ensure_one()
        if not self.date:
            return False
        has_tax = bool(self.tax_ids) if has_tax is None else has_tax
        violated = self.company_id._get_violated_lock_dates(self.date, has_tax, self.journal_id)
        if not violated:
            return False
        lock_date, field = violated[-1]
        return self.env._(
            "This date is on or before the %(lock)s lock date (%(lock_date)s). Choose a later date.",
            lock=lock_labels(self.env).get(field) or field, lock_date=format_date(self.env, lock_date))

    def _check_lines(self):
        self.ensure_one()
        lines = self.move_line_ids
        lines._ledgerline_check_reconcilable()
        return lines

    def action_reconcile(self):
        self.ensure_one()
        lines = self._check_lines()
        if self.mode == "write_off":
            self._reconcile_write_off(lines)
        elif self.mode == "transfer":
            self._reconcile_transfer(lines)
        else:
            if not self.is_single_account:
                raise UserError(self.env._("Items on different accounts cannot be reconciled directly. Use Transfer."))
            lines.reconcile()
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def _reconcile_write_off(self, lines):
        if not self.is_single_account:
            raise UserError(self.env._("Items on different accounts cannot be written off together. Use Transfer."))
        if not self.account_id:
            raise UserError(self.env._("Choose the account that receives the write-off."))
        if self.is_balanced:
            raise UserError(self.env._("The selected items already balance: nothing to write off."))
        if not self.date:
            raise UserError(self.env._("Choose the date of the write-off entry."))
        message = self._lock_message()
        if message:
            raise UserError(message)
        company = self.company_id
        account = lines.account_id
        partners = lines.partner_id
        partner = partners if len(partners) == 1 and all(lines.partner_id) else self.env["res.partner"]
        currency = self.currency_id
        diff_ac = self.difference
        diff_bal = self.difference_balance
        if currency == company.currency_id:
            diff_ac = diff_bal
        else:
            # Foreign items: the write-off is the foreign amount left, at the rate of the write-off date. What is
            # left of the residual in company currency is an exchange difference, which the reconciliation books on
            # its own; taking the whole residual (difference_balance) would bury it in the write-off account (F-21).
            if currency.is_zero(diff_ac):
                lines.reconcile()  # only an exchange difference is left: nothing to write off
                return self.env["account.move"]
            diff_bal = currency._convert(diff_ac, company.currency_id, company, self.date)
        # Item side: cancels the residual of the selected items; write-off side: the difference.
        item_vals = {
            "name": self.label, "account_id": account.id, "partner_id": partner.id, "currency_id": currency.id,
            "amount_currency": -diff_ac, "balance": -diff_bal,
        }
        write_off_vals = lines_with_taxes(
            self.env, company, currency, account=self.account_id, amount_currency=diff_ac, balance=diff_bal,
            label=self.label, partner=partner, taxes=self.tax_ids, analytic_distribution=self.analytic_distribution)
        move = self.env["account.move"].create({
            "move_type": "entry", "journal_id": self.journal_id.id, "date": self.date, "ref": self.label,
            "company_id": company.id,
            "line_ids": [Command.create(item_vals)] + [Command.create(v) for v in write_off_vals],
        })
        move.action_post()
        counterpart = move.line_ids.filtered(lambda l: l.account_id == account)
        (lines + counterpart).reconcile()
        return move

    def _reconcile_transfer(self, lines):
        target = self.transfer_account_id
        if not target:
            raise UserError(self.env._("Choose the account the balances are transferred to."))
        if not target.reconcile:
            raise UserError(self.env._("The target account does not allow reconciliation."))
        if not self.date:
            raise UserError(self.env._("Choose the date of the transfer entry."))
        message = self._lock_message(has_tax=False)
        if message:
            raise UserError(message)
        # Community moves the whole original balance of each item: a partly reconciled item would leave the
        # reconciled part behind on its account (F-22).
        if lines.filtered(lambda line: line.matched_debit_ids or line.matched_credit_ids):
            raise UserError(self.env._(
                "Some items are already partly reconciled: the transfer would move their whole original amount. "
                "Reconcile them on their own account or undo the partial reconciliation first."))
        # Community builds, posts and reconciles the transfer entry (BR-RC-04).
        entry_wizard = self.env["account.automatic.entry.wizard"].with_context(active_model="account.move.line").create({
            "action": "change_account",
            "move_line_ids": [Command.set(lines.ids)],
            "destination_account_id": target.id,
            "date": self.date,
            "journal_id": self.journal_id.id,
            "company_id": self.company_id.id,
        })
        result = entry_wizard.do_action()
        new_move = self.env["account.move"].browse(result["res_id"])
        to_reconcile = (lines + new_move.line_ids).filtered(
            lambda l: l.account_id == target and not l.reconciled)
        if len(to_reconcile) > 1:
            to_reconcile.reconcile()
        return new_move
