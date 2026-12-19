# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .common import LedgerlineCommon


@tagged("post_install", "-at_install")
class TestReportSecurity(LedgerlineCommon):
    """BR-SEC-01..06, BR-MC-01."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gl = cls.env.ref("ledgerline_reports.report_general_ledger")
        cls.company.ledgerline_cache_enabled = False
        cls.invoicing_user = new_test_user(
            cls.env, login="ll_invoicing", groups="account.group_account_invoice",
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)])
        cls.readonly_user = new_test_user(
            cls.env, login="ll_ro", groups="account.group_account_readonly",
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)])
        cls.basic_user = new_test_user(
            cls.env, login="ll_basic", groups="account.group_account_basic",
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)])

    def test_invoicing_user_cannot_run_reports(self):
        with self.assertRaises(AccessError):
            self.gl.with_user(self.invoicing_user).ledgerline_get_report(self.year_options(2025))

    def test_basic_user_cannot_run_reports(self):
        """§8 role matrix: Basic is for bank reconciliation, not for reports."""
        with self.assertRaises(AccessError):
            self.gl.with_user(self.basic_user).ledgerline_get_report(self.year_options(2025))

    def test_readonly_user_reads_reports(self):
        payload = self.gl.with_user(self.readonly_user).ledgerline_get_report(self.year_options(2025))
        self.assertTrue(payload["lines"])

    def test_menus_visible_to_readonly_only(self):
        menu = self.env.ref("ledgerline_reports.ledgerline_reports_menu_general_ledger")
        visible_ro = self.env["ir.ui.menu"].with_user(self.readonly_user)._visible_menu_ids()
        visible_inv = self.env["ir.ui.menu"].with_user(self.invoicing_user)._visible_menu_ids()
        self.assertIn(menu.id, visible_ro)
        self.assertNotIn(menu.id, visible_inv)

    def test_other_company_lines_not_visible(self):
        """BR-MC-01: lines of a company the user cannot access never count."""
        other = self.setup_other_company(name="LL Other")["company"]
        self.env["account.move"].with_company(other).create({
            "journal_id": self.env["account.journal"].search([("company_id", "=", other.id), ("type", "=", "general")], limit=1).id,
            "date": "2025-04-01",
            "line_ids": [
                Command.create({"account_id": self.env["account.account"].with_company(other).search([("company_ids", "in", other.id), ("account_type", "=", "asset_current")], limit=1).id, "debit": 99999.0}),
                Command.create({"account_id": self.env["account.account"].with_company(other).search([("company_ids", "in", other.id), ("account_type", "=", "income")], limit=1).id, "credit": 99999.0}),
            ],
        }).action_post()
        payload = self.gl.with_user(self.readonly_user).ledgerline_get_report(self.year_options(2025))
        self.assertEqual(payload["options"]["company_ids"], [self.company.id])
        # F-24: no line of the other company's accounts, and the total is the one of company A alone
        other_accounts = self.env["account.account"].search([("company_ids", "in", other.id)]) - \
            self.env["account.account"].search([("company_ids", "in", self.company.id)])
        shown = {line["id"] for line in payload["lines"]}
        self.assertFalse({f"H:gl/account_id:{account.id}" for account in other_accounts} & shown)
        alone = self.gl.with_context(allowed_company_ids=self.company.ids).ledgerline_get_report(self.year_options(2025))
        self.assertEqual(self.line_by_id(payload, "H:gl/total")["v"], self.line_by_id(alone, "H:gl/total")["v"])

    def test_cancel_only_own_token(self):
        self.assertFalse(self.gl.ledgerline_cancel("no such token"))
        self.assertFalse(self.gl.ledgerline_cancel("abc123"))
