# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo.tests import Form, new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

D = datetime.date


class LedgerlineClosingCommon(AccountTestInvoicingCommon):
    """Company with an empty ledger around the period to close (Oct 2025)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz="UTC", lang="en_US"))
        cls.company = cls.company_data["company"]
        cls.journal_bank = cls.company_data["default_journal_bank"]
        cls.journal_misc = cls.company_data["default_journal_misc"]
        cls.manager = new_test_user(
            cls.env, login="ll_lock_manager", name="Lan Tran",
            groups="account.group_account_manager,account.group_account_user",
            company_id=cls.company.id,
        )
        cls.readonly = new_test_user(
            cls.env, login="ll_lock_readonly", name="Rita Readonly",
            groups="account.group_account_readonly", company_id=cls.company.id,
        )
        cls.accountant = new_test_user(
            cls.env, login="ll_lock_accountant", name="Minh Le",
            groups="account.group_account_user", company_id=cls.company.id,
        )

    # -- helpers ----------------------------------------------------------
    def _wizard_form(self, user=None, company=None, **new_dates):
        env = self.env(user=user or self.manager)
        if company:
            env = env(context=dict(env.context, allowed_company_ids=[company.id]))
        form = Form(env["ledgerline.lock.date.wizard"])
        order = ["sale_lock_date", "purchase_lock_date", "tax_lock_date", "fiscalyear_lock_date", "hard_lock_date"]
        for field, day in new_dates.items():
            with form.line_ids.edit(order.index(field)) as line:
                line.new_date = day
        return form

    def _wizard(self, user=None, company=None, **new_dates):
        return self._wizard_form(user=user, company=company, **new_dates).save()

    def _checks(self, wizard):
        return {(c.lock_field, c.kind): c for c in wizard.check_ids}

    def _statement_line(self, day, amount=100.0, company_data=None):
        journal = (company_data or self.company_data)["default_journal_bank"]
        return self.env["account.bank.statement.line"].create({
            "journal_id": journal.id, "date": day, "payment_ref": f"LL {day}", "amount": amount,
        })

    def _misc_entry(self, day, post=False):
        move = self.env["account.move"].create({
            "move_type": "entry",
            "journal_id": self.journal_misc.id,
            "date": day,
            "line_ids": [
                (0, 0, {"account_id": self.company_data["default_account_revenue"].id, "credit": 50.0}),
                (0, 0, {"account_id": self.company_data["default_account_expense"].id, "debit": 50.0}),
            ],
        })
        if post:
            move.action_post()
        return move
