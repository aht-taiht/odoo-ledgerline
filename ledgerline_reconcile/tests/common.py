# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

D = datetime.date


class LedgerlineReconcileCommon(AccountTestInvoicingCommon):
    """Company with a bank journal, customers/vendors and helpers for invoices and transactions."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz="UTC", lang="en_US"))
        cls.company = cls.company_data["company"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.currency = cls.company_data["currency"]
        cls.receivable = cls.company_data["default_account_receivable"]
        cls.payable = cls.company_data["default_account_payable"]
        cls.revenue = cls.company_data["default_account_revenue"]
        cls.expense = cls.company_data["default_account_expense"]
        cls.basic = new_test_user(
            cls.env, login="ll_rec_basic", name="Bao Basic",
            groups="account.group_account_basic", company_id=cls.company.id,
        )
        cls.accountant = new_test_user(
            cls.env, login="ll_rec_accountant", name="Minh Le",
            groups="account.group_account_user", company_id=cls.company.id,
        )
        cls.readonly = new_test_user(
            cls.env, login="ll_rec_readonly", name="Rita Readonly",
            groups="account.group_account_readonly", company_id=cls.company.id,
        )
        cls.invoicing = new_test_user(
            cls.env, login="ll_rec_invoicing", name="Ivan Invoicing",
            groups="account.group_account_invoice", company_id=cls.company.id,
        )

    # -- helpers ----------------------------------------------------------
    @classmethod
    def _invoice(cls, amount, partner=None, move_type="out_invoice", day=None, currency=None, taxes=None,
                 payment_term=None, ref=None):
        day = day or D(2026, 10, 1)
        invoice = cls.env["account.move"].create({
            "move_type": move_type,
            "partner_id": (partner or cls.partner_a).id,
            "invoice_date": day,
            "date": day,
            "currency_id": (currency or cls.currency).id,
            "invoice_payment_term_id": payment_term.id if payment_term else False,
            "ref": ref,
            "invoice_line_ids": [Command.create({
                "name": "line", "quantity": 1, "price_unit": amount,
                "tax_ids": [Command.set(taxes.ids if taxes else [])],
            })],
        })
        invoice.action_post()
        return invoice

    @classmethod
    def _term_line(cls, invoice):
        return invoice.line_ids.filtered(lambda l: l.account_id.account_type in ("asset_receivable", "liability_payable"))

    @classmethod
    def _st_line(cls, amount, label="Transfer", day=None, partner=None, journal=None, **vals):
        return cls.env["account.bank.statement.line"].create({
            "journal_id": (journal or cls.bank).id,
            "date": day or D(2026, 10, 15),
            "payment_ref": label,
            "amount": amount,
            "partner_id": partner.id if partner else False,
            **vals,
        })

    def _balances(self):
        """Balance of every account (for Undo checks)."""
        self.env.flush_all()
        rows = self.env["account.move.line"]._read_group(
            [("company_id", "=", self.company.id), ("parent_state", "=", "posted")], ["account_id"], ["balance:sum"])
        return {account.id: round(total, 2) for account, total in rows if round(total, 2)}
