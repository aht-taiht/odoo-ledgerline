# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.modules.module import get_manifest
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestInstall(TransactionCase):
    """auto_install with ``ledgerline_reports``, ``l10n_vn`` and ``l10n_vn_tt99_core``; data and settings."""

    def test_auto_install_manifest(self):
        manifest = get_manifest("l10n_vn_tt99_statements")
        self.assertTrue(manifest["auto_install"])
        self.assertEqual(set(manifest["depends"]), {"ledgerline_reports", "l10n_vn", "l10n_vn_tt99_core"})
        self.assertEqual(manifest["license"], "LGPL-3")
        self.assertTrue(manifest["version"].startswith("20.0."))

    def test_module_installed_and_auto(self):
        module = self.env["ir.module.module"].search([("name", "=", "l10n_vn_tt99_statements")])
        self.assertEqual(module.state, "installed")
        self.assertTrue(module.auto_install)
        self.assertEqual(set(module.dependencies_id.mapped("name")), {"ledgerline_reports", "l10n_vn", "l10n_vn_tt99_core"})

    def test_reports_available_for_the_vietnam_chart(self):
        for xmlid in ("vn_report_b01", "vn_report_b02", "vn_report_b03d", "vn_report_b03i", "vn_report_b09",
                      "vn_report_trial_balance"):
            report = self.env.ref(f"l10n_vn_tt99_statements.{xmlid}")
            self.assertEqual(report.availability_condition, "coa", xmlid)
            self.assertEqual(report.chart_template, "vn", xmlid)
            self.assertTrue(report.ledgerline_handler.startswith("ledgerline.handler.vn."), xmlid)
            self.assertIn(report.ledgerline_handler, self.env, xmlid)

    def test_every_expression_is_supported(self):
        """No formula of the package is rejected by the engine (custom engines are registered)."""
        engines = self.env["ledgerline.handler.vn.base"]._ledgerline_custom_engines()
        for xmlid in ("vn_report_b01", "vn_report_b02", "vn_report_b03d", "vn_report_b03i", "vn_report_b09"):
            report = self.env.ref(f"l10n_vn_tt99_statements.{xmlid}")
            for expression in report.line_ids.expression_ids.filtered(lambda e: e.engine == "custom"):
                self.assertIn(expression.formula.split("(")[0], engines, expression.formula)

    def test_vat_return_has_the_vn_handler(self):
        self.assertEqual(self.env.ref("l10n_vn.form_01_gtgt_report").ledgerline_handler, "ledgerline.handler.vn.tax")

    def test_company_defaults(self):
        company = self.env.company
        self.assertEqual(company.ledgerline_vn_dual_side_prefixes, "131,331,1388,3388,141,334,136,336")
        self.assertEqual(company._ledgerline_vn_dual_side_list(), ("131", "331", "1388", "3388", "141", "334", "136", "336"))

    def test_menus_are_in_the_tt99_folder(self):
        """The statements hang under TT99 > Financial reports of the core module, not in a folder of their own."""
        folder = self.env.ref("l10n_vn_tt99_core.menu_tt99_bao_cao_tai_chinh")
        names = ("ledgerline_vn_menu_b01", "ledgerline_vn_menu_b02", "ledgerline_vn_menu_b03",
                 "ledgerline_vn_menu_b09", "ledgerline_vn_menu_trial_balance")
        for name in names:
            menu = self.env.ref(f"l10n_vn_tt99_statements.{name}")
            self.assertEqual(menu.parent_id, folder, name)
            self.assertEqual(menu.group_ids, self.env.ref("account.group_account_readonly"), name)
        self.assertFalse(self.env.ref("l10n_vn_tt99_statements.l10n_vn_tt99_statements_menu_vietnam", raise_if_not_found=False))
