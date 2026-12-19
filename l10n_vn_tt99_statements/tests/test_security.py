# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import VnCommon


@tagged("post_install", "-at_install")
class TestVnSecurity(VnCommon):
    """Access rights and multi-company (BR-SEC, BR-MC)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.readonly = cls.create_user("vn_ro", "account.group_account_readonly")
        cls.invoicing = cls.create_user("vn_inv", "account.group_account_invoice")
        cls.manager = cls.create_user("vn_mgr", "account.group_account_manager")
        cls.company.ledgerline_cache_enabled = False
        cls.b01 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b01")

    def test_readonly_user_reads_the_statements(self):
        payload = self.b01.with_user(self.readonly).ledgerline_get_report(self.as_of("2026-12-31"))
        self.assertTrue(payload["lines"])
        for report in ("vn_report_b02", "vn_report_b03d", "vn_report_b03i", "vn_report_trial_balance"):
            payload = self.env.ref(f"l10n_vn_tt99_statements.{report}").with_user(self.readonly).ledgerline_get_report(
                self.year_options(2026))
            self.assertTrue(payload["lines"], report)

    def test_invoicing_user_cannot_read_the_statements(self):
        with self.assertRaises(AccessError):
            self.b01.with_user(self.invoicing).ledgerline_get_report(self.as_of("2026-12-31"))

    def test_cashflow_map_rights(self):
        rule = self.env["ledgerline.vn.cashflow.map"].search([], limit=1)
        self.assertTrue(rule.with_user(self.readonly).account_prefix)
        with self.assertRaises(AccessError):
            rule.with_user(self.readonly).write({"line_code": "02"})
        own = self.env["ledgerline.vn.cashflow.map"].with_user(self.manager).create({
            "account_prefix": "999", "line_code": "07", "direction": "out", "company_id": self.company.id})
        own.write({"sequence": 5})
        with self.assertRaises(AccessError):
            self.env["ledgerline.vn.cashflow.map"].with_user(self.invoicing).search([])

    def test_shared_mapping_rules_are_changed_by_administrators_only(self):
        """F-12: a manager of one company cannot change the rules every company shares; it adds rules of its own."""
        Map = self.env["ledgerline.vn.cashflow.map"]
        shared = Map.search([("company_id", "=", False)], limit=1)
        with self.assertRaises(AccessError):
            shared.with_user(self.manager).write({"line_code": "07"})
        with self.assertRaises(AccessError):
            Map.with_user(self.manager).create({"account_prefix": "998", "line_code": "07", "direction": "out"})
        administrator = self.create_user("vn_sys", "account.group_account_manager,base.group_system")
        shared.with_user(administrator).write({"sequence": 7})
        self.assertEqual(shared.sequence, 7)

    def test_menus_visible_to_readonly_only(self):
        menu = self.env.ref("l10n_vn_tt99_statements.ledgerline_vn_menu_b01")
        visible_ro = self.env["ir.ui.menu"].with_user(self.readonly)._visible_menu_ids()
        visible_inv = self.env["ir.ui.menu"].with_user(self.invoicing)._visible_menu_ids()
        self.assertIn(menu.id, visible_ro)
        self.assertNotIn(menu.id, visible_inv)

    def test_settings_block_for_managers_only(self):
        view = self.env.ref("l10n_vn_tt99_statements.res_config_settings_view_form")
        self.assertIn('groups="account.group_account_manager"', view.arch_db)

    def test_other_company_entries_are_not_counted(self):
        other = self.setup_other_company(name="VN other")["company"]
        self.entry("2026-05-05", ("112", 777, 0), ("41111", 0, 777), company=other)
        payload = self.b01.with_user(self.readonly).ledgerline_get_report(self.as_of("2026-12-31"))
        self.assertEqual(payload["options"]["company_ids"], [self.company.id])
        self.assertEqual(self.value(payload, "B01_280"), 1487 * 1_000_000)

    def test_mapping_rule_of_another_company_is_hidden(self):
        other = self.setup_other_company(name="VN other 2")["company"]
        rule = self.env["ledgerline.vn.cashflow.map"].create({
            "account_prefix": "888", "line_code": "07", "direction": "out", "company_id": other.id})
        visible = self.env["ledgerline.vn.cashflow.map"].with_user(self.readonly).search([("id", "=", rule.id)])
        self.assertFalse(visible)
        shared = self.env["ledgerline.vn.cashflow.map"].with_user(self.readonly).search([("company_id", "=", False)])
        self.assertTrue(shared)

    def test_each_company_uses_its_own_mapping_rules(self):
        other = self.setup_other_company(name="VN other 3")["company"]
        self.env["ledgerline.vn.cashflow.map"].create({
            "account_prefix": "211", "line_code": "07", "direction": "out", "company_id": other.id})
        direct = self.env.ref("l10n_vn_tt99_statements.vn_report_b03d")
        payload = self.payload(direct, self.year_options(2026))
        self.assertEqual(self.value(payload, "B03D_21", "balance", "p0"), -60 * 1_000_000)
