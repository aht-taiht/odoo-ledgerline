# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from .common import D, LedgerlineClosingCommon


@tagged("post_install", "-at_install")
class TestClosingSecurity(LedgerlineClosingCommon):

    def test_readonly_can_view_not_change(self):
        """AC-G-LK-1 / AC-31.2: Readonly sees the screen but cannot change dates."""
        wizard = self._wizard(user=self.readonly)
        self.assertFalse(wizard.is_manager)
        self.assertFalse(wizard.can_save)
        with self.assertRaises(AssertionError):  # line_ids readonly in the form
            self._wizard_form(user=self.readonly, fiscalyear_lock_date=D(2025, 10, 31))
        wizard.line_ids[3].new_date = D(2025, 10, 31)  # forced through RPC
        with self.assertRaises(AccessError):
            wizard.action_save()
        with self.assertRaises(AccessError):
            wizard.line_ids[0].action_add_exception()
        self.assertFalse(self.company.fiscalyear_lock_date)

    def test_menu_action_opens_saved_wizard(self):
        """S-12 entry point: the server action opens a saved wizard of the active company, for Readonly too."""
        action = self.env.ref("ledgerline_closing.ledgerline_lock_date_wizard_action").with_user(self.readonly).run()
        self.assertEqual(action["res_model"], "ledgerline.lock.date.wizard")
        wizard = self.env["ledgerline.lock.date.wizard"].with_user(self.readonly).browse(action["res_id"])
        self.assertEqual(wizard.create_uid, self.readonly)
        self.assertEqual(len(wizard.line_ids), 5)

    def test_full_accounting_cannot_change(self):
        """BR-LK-01: Full Accounting (not Administrator) cannot change lock dates either."""
        wizard = self._wizard(user=self.accountant)
        wizard.line_ids[0].new_date = D(2025, 10, 31)
        with self.assertRaises(AccessError):
            wizard.action_save()

    def test_readonly_cannot_create_or_revoke_exception(self):
        """AC-G-LK-1: no exception wizard for Readonly; Community refuses Revoke."""
        with self.assertRaises(AccessError):
            self.env["ledgerline.lock.exception.wizard"].with_user(self.readonly).create({
                "lock_date_field": "fiscalyear_lock_date", "lock_date": D(2025, 9, 30), "reason": "x"})
        self.company.sudo().fiscalyear_lock_date = D(2025, 10, 31)
        exception = self.env["account.lock_exception"].with_user(self.manager).create({
            "lock_date_field": "fiscalyear_lock_date", "lock_date": D(2025, 9, 30), "reason": "x"})
        with self.assertRaises(UserError):
            exception.with_user(self.readonly).action_revoke()
        self.assertEqual(exception.state, "active")

    def test_administrator_without_settings_rights(self):
        """ADR-T18: an accounting administrator without Settings rights can save lock dates."""
        self.assertFalse(self.manager.has_group("base.group_erp_manager"))
        with self.assertRaises(AccessError):
            self.company.with_user(self.manager).write({"sale_lock_date": D(2025, 10, 31)})
        self._wizard(sale_lock_date=D(2025, 10, 31)).action_save()
        self.assertEqual(self.company.sale_lock_date, D(2025, 10, 31))

    def test_transient_records_are_private(self):
        """Wizards are only visible to their creator (transient model access)."""
        wizard = self._wizard()
        self.assertFalse(self.env["ledgerline.lock.date.wizard"].with_user(self.readonly).search(
            [("id", "=", wizard.id)]))

    def test_menus_visible_for_readonly(self):
        """`04` §2: Closing › Lock Dates / Lock Exceptions visible to Readonly+, hidden for Invoicing."""
        invoicing = new_test_user(self.env, login="ll_lock_invoicing", groups="account.group_account_invoice")
        menus = self.env.ref("ledgerline_closing.ledgerline_closing_menu_lock_dates") \
            | self.env.ref("ledgerline_closing.ledgerline_closing_menu_lock_exceptions")
        visible = self.env["ir.ui.menu"].with_user(self.readonly)._visible_menu_ids()
        self.assertTrue(set(menus.ids) <= visible)
        visible = self.env["ir.ui.menu"].with_user(invoicing)._visible_menu_ids()
        self.assertFalse(set(menus.ids) & visible)


@tagged("post_install", "-at_install")
class TestClosingMultiCompany(LedgerlineClosingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_b_data = cls.setup_other_company(name="LL Company B")
        cls.company_b = cls.company_b_data["company"]
        cls.manager.write({"company_ids": [(4, cls.company_b.id)]})

    def test_wizard_works_on_the_active_company(self):
        """Multi-company: the screen reads and writes the active company only."""
        self.company_b.sudo().sale_lock_date = D(2025, 6, 30)
        wizard = self._wizard(company=self.company_b, sale_lock_date=D(2025, 9, 30))
        self.assertEqual(wizard.company_id, self.company_b)
        self.assertEqual(wizard.line_ids[0].current_date, D(2025, 6, 30))
        wizard.action_save()
        self.assertEqual(self.company_b.sale_lock_date, D(2025, 9, 30))
        self.assertFalse(self.company.sale_lock_date)

    def test_checks_ignore_other_companies(self):
        """Multi-company: unreconciled transactions of company B do not block company A."""
        self._statement_line(D(2025, 10, 15), company_data=self.company_b_data)
        wizard = self._wizard(fiscalyear_lock_date=D(2025, 10, 31))
        self.assertTrue(wizard.can_save)
        wizard_b = self._wizard(company=self.company_b, fiscalyear_lock_date=D(2025, 10, 31))
        self.assertFalse(wizard_b.can_save)

    def test_exception_list_limited_to_allowed_companies(self):
        """S-14: the list shows exceptions of the selected companies only."""
        self.company.sudo().fiscalyear_lock_date = D(2025, 10, 31)
        self.company_b.sudo().fiscalyear_lock_date = D(2025, 10, 31)
        Exception_ = self.env["account.lock_exception"].with_user(self.manager)
        exc_a = Exception_.with_company(self.company).create({
            "lock_date_field": "fiscalyear_lock_date", "lock_date": D(2025, 9, 30), "reason": "A"})
        exc_b = Exception_.with_company(self.company_b).create({
            "company_id": self.company_b.id,
            "lock_date_field": "fiscalyear_lock_date", "lock_date": D(2025, 9, 30), "reason": "B"})
        action = self.env["ir.actions.act_window"]._for_xml_id("ledgerline_closing.ledgerline_lock_exception_action")
        domain = safe_eval(action["domain"], {"allowed_company_ids": [self.company.id]})
        found = self.env["account.lock_exception"].with_context(active_test=False).search(domain)
        self.assertIn(exc_a, found)
        self.assertNotIn(exc_b, found)
        wizard_b = self._wizard(company=self.company_b)
        self.assertEqual(wizard_b.exception_ids, exc_b)
