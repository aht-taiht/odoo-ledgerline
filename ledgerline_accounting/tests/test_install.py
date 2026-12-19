# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.addons.ledgerline_accounting import post_init_hook, uninstall_hook
from odoo.tests import TransactionCase, new_test_user, tagged

BUNDLE_MODULES = (
    "ledgerline_reports",
    "ledgerline_reconcile",
    "ledgerline_closing",
    "ledgerline_deferral",
)

DEPENDENCY_MENUS = (
    "ledgerline_reports.ledgerline_reports_menu_ledgers",
    "ledgerline_reconcile.ledgerline_reconcile_menu_bank",
    "ledgerline_closing.ledgerline_closing_menu_lock_dates",
    "ledgerline_deferral.ledgerline_deferral_menu_entries",
)


@tagged("post_install", "-at_install")
class TestAccountingBundle(TransactionCase):
    """Behaviour of the installable bundle on top of the four component modules."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.finance_menu = cls.env.ref("account.menu_finance")
        cls.manager_group = cls.env.ref("account.group_account_manager")
        cls.accountant_group = cls.env.ref("account.group_account_user")

    def _bundle_modules(self):
        return self.env["ir.module.module"].search([("name", "in", BUNDLE_MODULES)])

    def _menu_name(self, lang):
        self.finance_menu.invalidate_recordset(["name"])
        return self.finance_menu.with_context(lang=lang).name

    def _has_full_accounting(self):
        self.env.invalidate_all()
        return self.env.ref("base.user_admin").has_group("account.group_account_user")

    def test_bundle_installs_the_four_component_modules(self):
        """The bundle pulls in reports, reconciliation, closing and deferrals."""
        modules = self._bundle_modules()
        self.assertEqual(sorted(modules.mapped("name")), sorted(BUNDLE_MODULES))
        for module in modules:
            self.assertEqual(module.state, "installed", module.name)
            self.assertFalse(module.application, f"{module.name} is a component, not an app")

    def test_manager_group_implies_full_accounting(self):
        """Q-BA-13 (a): Administrator gains Full Accounting while the bundle is installed."""
        self.manager_group.invalidate_recordset(["implied_ids"])
        self.assertIn(self.accountant_group, self.manager_group.implied_ids)
        self.assertIn(self.accountant_group, self.manager_group.all_implied_ids)
        self.assertTrue(
            self._has_full_accounting(),
            "the admin user must actually hold Full Accounting through the implication",
        )

    def test_finance_menu_is_relabelled_to_accounting(self):
        """Q-UX-01 (a): the root menu is renamed while the bundle is installed."""
        self.assertEqual(self._menu_name("en_US"), "Accounting")

    def test_vietnamese_label_is_written(self):
        """The menu has a Vietnamese label when the language is active."""
        self.assertTrue(self.env["res.lang"]._activate_lang("vi_VN"))
        post_init_hook(self.env)
        self.assertEqual(self._menu_name("vi_VN"), "Kế toán")

    def test_uninstall_hook_restores_label_and_implication(self):
        """Uninstalling undoes both bundle-wide changes."""
        self.env["res.lang"]._activate_lang("vi_VN")
        post_init_hook(self.env)

        uninstall_hook(self.env)

        self.assertEqual(self._menu_name("en_US"), "Invoicing")
        self.assertEqual(self._menu_name("vi_VN"), "Hóa đơn")
        self.manager_group.invalidate_recordset(["implied_ids"])
        self.assertNotIn(self.accountant_group, self.manager_group.implied_ids)
        self.assertFalse(self._has_full_accounting())

        # Restore the bundle so a failure in a later test is not caused by this one.
        post_init_hook(self.env)
        self.assertEqual(self._menu_name("en_US"), "Accounting")

    def test_ledgerline_menus_follow_the_accounting_role_matrix(self):
        """AC-G-SEC-1 / §8: Invoicing sees nothing, Basic only the bank, Readonly reads, Accountant works."""
        company = self.env.company
        menus = {
            "report": self.env.ref("ledgerline_reports.ledgerline_reports_menu_general_ledger"),
            "bank": self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_bank"),
            "import": self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_import"),
            "items": self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_reconciliation"),
            "closing": self.env.ref("ledgerline_closing.ledgerline_closing_menu_lock_dates"),
            "deferred": self.env.ref("ledgerline_deferral.ledgerline_deferral_menu_expense"),
            "config": self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_config"),
        }

        def visible(groups):
            user = new_test_user(
                self.env, login=f"ll_bundle_{groups.rsplit('.', 1)[-1]}", groups=groups,
                company_id=company.id, company_ids=[Command.set(company.ids)])
            return self.env["ir.ui.menu"].with_user(user)._visible_menu_ids()

        invoicing = visible("account.group_account_invoice")
        self.assertFalse({menu.id for menu in menus.values()} & invoicing)

        basic = visible("account.group_account_basic")
        self.assertIn(menus["bank"].id, basic)
        self.assertIn(menus["import"].id, basic)
        self.assertNotIn(menus["report"].id, basic)
        self.assertNotIn(menus["items"].id, basic)
        self.assertNotIn(menus["closing"].id, basic)

        readonly = visible("account.group_account_readonly")
        self.assertIn(menus["report"].id, readonly)
        self.assertIn(menus["bank"].id, readonly)
        self.assertNotIn(menus["import"].id, readonly)
        self.assertNotIn(menus["items"].id, readonly)
        self.assertIn(menus["closing"].id, readonly)
        self.assertIn(menus["deferred"].id, readonly)

        accountant = visible("account.group_account_user")
        self.assertIn(menus["report"].id, accountant)
        self.assertIn(menus["items"].id, accountant)
        self.assertIn(menus["closing"].id, accountant)
        self.assertIn(menus["deferred"].id, accountant)
        self.assertNotIn(menus["config"].id, accountant)

        manager = visible("account.group_account_manager")
        self.assertIn(menus["config"].id, manager)

    def test_uninstall_hook_keeps_component_modules_working(self):
        """Running the uninstall hook does not uninstall or break the component modules."""
        uninstall_hook(self.env)

        for module in self._bundle_modules():
            self.assertEqual(module.state, "installed", module.name)
        for xmlid in DEPENDENCY_MENUS:
            self.assertTrue(self.env.ref(xmlid, raise_if_not_found=False), xmlid)

        post_init_hook(self.env)
