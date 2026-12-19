# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

D = datetime.date


class LedgerlineDeferralCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz="UTC", lang="en_US"))
        cls.company = cls.company_data["company"]
        cls.journal_misc = cls.company_data["default_journal_misc"]
        cls.journal_purchase = cls.company_data["default_journal_purchase"]
        cls.journal_sale = cls.company_data["default_journal_sale"]
        cls.account_expense = cls.company_data["default_account_expense"]
        cls.account_revenue = cls.company_data["default_account_revenue"]
        cls.account_prepaid = cls.company_data["default_account_deferred_expense"]
        cls.account_deferred_revenue = cls.company_data["default_account_deferred_revenue"]
        cls.company.write({
            "ledgerline_cache_enabled": False,
            "ledgerline_deferral_expense_journal_id": cls.journal_misc.id,
            "ledgerline_deferral_expense_account_id": cls.account_prepaid.id,
            "ledgerline_deferral_expense_mode": "on_validation",
            "ledgerline_deferral_expense_method": "month",
            "ledgerline_deferral_expense_periodicity": "month",
            "ledgerline_deferral_revenue_journal_id": cls.journal_misc.id,
            "ledgerline_deferral_revenue_account_id": cls.account_deferred_revenue.id,
            "ledgerline_deferral_revenue_mode": "on_validation",
            "ledgerline_deferral_revenue_method": "month",
            "ledgerline_deferral_revenue_periodicity": "month",
            "ledgerline_deferral_future_posting": "at_date",
        })
        cls.manager = new_test_user(
            cls.env, login="ll_def_manager", name="Lan Tran",
            groups="account.group_account_manager,account.group_account_user,"
                   "ledgerline_deferral.group_ledgerline_deferral",
            company_id=cls.company.id)
        cls.readonly = new_test_user(
            cls.env, login="ll_def_readonly", name="Rita Readonly",
            groups="account.group_account_readonly,ledgerline_deferral.group_ledgerline_deferral",
            company_id=cls.company.id)
        cls.invoicing = new_test_user(
            cls.env, login="ll_def_invoicing", name="Ivy Invoicing",
            groups="account.group_account_invoice,ledgerline_deferral.group_ledgerline_deferral",
            company_id=cls.company.id)

    # -- helpers ----------------------------------------------------------
    def _bill(self, amount=1200.0, start=D(2024, 1, 1), end=D(2024, 12, 31),
              date=D(2024, 1, 1), account=None, journal=None, partner=None, post=True,
              with_dates=True):
        move = self.env["account.move"].with_company(self.company).create({
            "move_type": "in_invoice",
            "partner_id": (partner or self.partner_a).id,
            "invoice_date": date,
            "date": date,
            "journal_id": (journal or self.journal_purchase).id,
            "invoice_line_ids": [Command.create({
                "name": "Service",
                "account_id": (account or self.account_expense).id,
                "quantity": 1.0,
                "price_unit": amount,
                "tax_ids": [Command.clear()],
                **({"ledgerline_deferral_start_date": start,
                    "ledgerline_deferral_end_date": end} if with_dates else {}),
            })],
        })
        if post:
            move.action_post()
        return move

    def _invoice(self, amount=1200.0, start=D(2024, 1, 1), end=D(2024, 12, 31),
                 date=D(2024, 1, 1), account=None, journal=None, partner=None, post=True,
                 with_dates=True):
        move = self.env["account.move"].with_company(self.company).create({
            "move_type": "out_invoice",
            "partner_id": (partner or self.partner_a).id,
            "invoice_date": date,
            "date": date,
            "journal_id": (journal or self.journal_sale).id,
            "invoice_line_ids": [Command.create({
                "name": "Service",
                "account_id": (account or self.account_revenue).id,
                "quantity": 1.0,
                "price_unit": amount,
                "tax_ids": [Command.clear()],
                **({"ledgerline_deferral_start_date": start,
                    "ledgerline_deferral_end_date": end} if with_dates else {}),
            })],
        })
        if post:
            move.action_post()
        return move

    def _deferral_moves(self, invoice, role=None):
        domain = [("ledgerline_deferral_origin_move_id", "=", invoice.id)]
        if role:
            domain.append(("ledgerline_deferral_role", "=", role))
        return self.env["account.move"].search(domain)

    def _wizard(self, kind="expense", date=D(2024, 6, 30), date_from=D(2024, 6, 1), company=None):
        company = company or self.company
        return self.env["ledgerline.deferral.generate.wizard"].with_company(company).create({
            "company_id": company.id,
            "kind": kind,
            "date": date,
            "date_from": date_from,
        })
