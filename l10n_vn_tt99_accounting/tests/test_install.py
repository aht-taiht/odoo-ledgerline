# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

# Every module of the suite that runs on Community (R7: no retail price method on Odoo 20 yet).
SUITE = (
    "ledgerline_accounting",
    "l10n_vn_tt99_core",
    "l10n_vn_tt99_counterpart",
    "l10n_vn_tt99_migration",
    "l10n_vn_pit",
    "l10n_vn_tt99_statements",
    "l10n_vn_tt99_ledgers",
    "l10n_vn_tt99_stock_ledgers",
    "l10n_vn_tt99_tax",
    "l10n_vn_tax_compliance",
    "l10n_vn_tt99_closing",
    "l10n_vn_tt99_documents",
)

# Folder of the TT99 menu -> least number of entries an accountant must find in it.
FOLDERS = {
    "l10n_vn_tt99_core.menu_tt99_bao_cao_tai_chinh": 5,   # B01, B02, B03, B09, trial balance
    "l10n_vn_tt99_core.menu_tt99_so_ke_toan": 14,         # 13 books + the inventory ledger
    "l10n_vn_tt99_core.menu_tt99_bao_cao_thue": 4,        # VAT listing, CIT, PIT...
    "l10n_vn_tt99_core.menu_tt99_chung_tu_ke_toan": 3,    # vouchers, warehouse slips, payroll sheet
}


@tagged("post_install", "-at_install")
class TestVietnamAccountingBundle(TransactionCase):
    """The bundle installs the whole Community suite and nothing from Enterprise."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bundle = cls.env["ir.module.module"].search([("name", "=", "l10n_vn_tt99_accounting")])

    def test_bundle_declares_every_module_of_the_suite(self):
        self.assertEqual(self.bundle.state, "installed")
        self.assertEqual(set(SUITE) - set(self.bundle.dependencies_id.mapped("name")), set())

    def test_every_module_of_the_suite_is_installed(self):
        modules = self.env["ir.module.module"].search([("name", "in", SUITE)])
        self.assertEqual(sorted(modules.mapped("name")), sorted(SUITE))
        self.assertEqual({m.state for m in modules}, {"installed"})

    def test_the_joining_modules_came_with_the_bundle(self):
        """closing joins ``ledgerline_closing`` with the statements: it installs itself, nobody asks for it twice."""
        closing = self.env["ir.module.module"].search([("name", "=", "l10n_vn_tt99_closing")])
        self.assertEqual(closing.state, "installed")

    def test_nothing_in_the_dependency_tree_needs_enterprise(self):
        """The claim of the app is "Community": no module below it is under the Enterprise licence."""
        tree = self.bundle.upstream_dependencies(exclude_states=("uninstallable", "to remove"))
        self.assertGreater(len(tree), 20)
        enterprise = tree.filtered(lambda m: (m.license or "").startswith("OEEL") or m.name in (
            "account_accountant", "account_asset", "account_reports", "hr_payroll", "l10n_vn_reports"))
        self.assertEqual(enterprise.mapped("name"), [])

    def test_the_bundle_is_the_app_the_rest_are_components(self):
        self.assertTrue(self.bundle.application)
        vietnamese = self.env["ir.module.module"].search([("name", "in", SUITE), ("name", "like", "l10n_vn%")])
        self.assertEqual([m.name for m in vietnamese if m.application], [])

    def test_an_accountant_finds_every_folder_of_the_tt99_menu_filled(self):
        accountant = new_test_user(self.env, login="vn_bundle_accountant", groups="account.group_account_user")
        visible = self.env["ir.ui.menu"].with_user(accountant)._visible_menu_ids()
        for xmlid, least in FOLDERS.items():
            folder = self.env.ref(xmlid)
            shown = folder.child_id.filtered(lambda menu: menu.id in visible)
            self.assertGreaterEqual(len(shown), least, f"{xmlid}: {shown.mapped('name')}")

    def test_the_closing_wizard_is_in_the_closing_menu(self):
        accountant = new_test_user(self.env, login="vn_bundle_accountant_2", groups="account.group_account_user")
        visible = self.env["ir.ui.menu"].with_user(accountant)._visible_menu_ids()
        menu = self.env.ref("l10n_vn_tt99_closing.menu_vn_closing_wizard")
        self.assertIn(menu.id, visible)
        self.assertEqual(menu.parent_id, self.env.ref("account.account_closing_menu"))
