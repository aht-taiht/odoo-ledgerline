# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import D, ClosingCommon

GLOBAL = "fiscalyear_lock_date"


@tagged("post_install", "-at_install")
class TestVnLockChecks(ClosingCommon):
    """The checks of the Vietnam books added to the pre-lock checks of ``ledgerline_closing``."""

    def close_2026(self, last_step=True):
        """The closing entries of 2026 (revenue 302, costs 205, profit 97), as the wizard of the module posts them."""
        e = self.entry
        e("2026-12-31", ("511", 300, 0), ("911", 0, 300))
        e("2026-12-31", ("711", 2, 0), ("911", 0, 2))
        e("2026-12-31", ("911", 205, 0), ("632", 0, 180), ("642", 0, 20), ("635", 0, 5))
        if last_step:
            e("2026-12-31", ("911", 97, 0), ("4212", 0, 97))

    def test_accounts_not_closed_to_911_warn_at_year_end(self):
        """Locking the year with income and expense accounts still open is allowed but warned, with the accounts named."""
        check = self.checks(self.lock_wizard(**{GLOBAL: D(2026, 12, 31)}))[(GLOBAL, "vn_closing")]
        self.assertEqual((check.severity, check.count), ("warn", 5))
        for code in ("511", "632", "642", "635", "711"):
            self.assertIn(code, check.message)
        action = check.action_open()
        self.assertEqual(len(self.env[action["res_model"]].search(action["domain"])), 5)

    def test_year_closed_to_911_and_4212_is_ok(self):
        self.close_2026()
        check = self.checks(self.lock_wizard(**{GLOBAL: D(2026, 12, 31)}))[(GLOBAL, "vn_closing")]
        self.assertEqual((check.severity, check.count), ("ok", 0))

    def test_result_left_on_911_warns(self):
        """Profit moved to 911 but not on to 4212: the account 911 itself is listed."""
        self.close_2026(last_step=False)
        check = self.checks(self.lock_wizard(**{GLOBAL: D(2026, 12, 31)}))[(GLOBAL, "vn_closing")]
        self.assertEqual((check.severity, check.count), ("warn", 1))
        self.assertIn("911", check.message)

    def test_a_year_closed_in_the_past_is_ok(self):
        check = self.checks(self.lock_wizard(**{GLOBAL: D(2025, 12, 31)}))[(GLOBAL, "vn_closing")]
        self.assertEqual(check.severity, "ok")

    def test_no_closing_check_in_the_middle_of_the_year(self):
        """R2: income and expense accounts are open during the year; the warning is for the last day of the year."""
        self.assertNotIn((GLOBAL, "vn_closing"), self.checks(self.lock_wizard(**{GLOBAL: D(2026, 6, 30)})))

    def test_hard_lock_is_checked_like_the_global_lock(self):
        self.assertEqual(
            self.checks(self.lock_wizard(hard_lock_date=D(2026, 12, 31)))[("hard_lock_date", "vn_closing")].severity,
            "warn")

    def test_balanced_statement_is_ok(self):
        checks = self.checks(self.lock_wizard(**{GLOBAL: D(2026, 12, 31)}))
        self.assertEqual(checks[(GLOBAL, "vn_unbalanced")].severity, "ok")
        self.assertEqual(checks[(GLOBAL, "vn_unmapped")].severity, "ok")

    def test_account_outside_the_statement_warns_before_the_lock(self):
        """BR-VN-05 of B01 at the lock date: an account with a balance that no line reads unbalances the statement."""
        self.env["account.account"].create({
            "code": "199", "name": "Not in the chart", "account_type": "asset_current",
            "company_ids": [(6, 0, self.company.ids)]})
        self.entry("2026-02-10", ("199", 5, 0), ("112", 0, 5))
        checks = self.checks(self.lock_wizard(**{GLOBAL: D(2026, 6, 30)}))
        self.assertEqual(checks[(GLOBAL, "vn_unmapped")].severity, "warn")
        self.assertIn("199", checks[(GLOBAL, "vn_unmapped")].message)
        self.assertEqual(checks[(GLOBAL, "vn_unbalanced")].severity, "warn")
        self.assertTrue(self.lock_wizard(**{GLOBAL: D(2026, 6, 30)}).can_save)   # R3: a warning, not a block

    def test_profit_left_in_4212_warns_then_clears(self):
        """F-11: the profit of 2025 closed to 4212 is moved to 4211 at the start of the next year."""
        check = self.checks(self.lock_wizard(**{GLOBAL: D(2026, 12, 31)}))[(GLOBAL, "vn_retained")]
        self.assertEqual(check.severity, "warn")
        self.entry("2026-01-01", ("4212", 50, 0), ("4211", 0, 50))
        check = self.checks(self.lock_wizard(**{GLOBAL: D(2026, 12, 31)}))[(GLOBAL, "vn_retained")]
        self.assertEqual(check.severity, "ok")

    def test_company_without_the_vietnam_chart_is_left_alone(self):
        """The module is installed with the others: a company on another chart sees only the checks of ``ledgerline_closing``."""
        other = self.setup_other_company(name="No VN chart")["company"]
        other.chart_template = False
        manager = self.create_user("vn_close_other", "account.group_account_manager", company=other)
        wizard = self.lock_wizard(user=manager, company=other, **{GLOBAL: D(2026, 12, 31)})
        self.assertFalse([c for c in wizard.check_ids if c.kind.startswith("vn_")])
        self.assertTrue(wizard.check_ids)   # the common checks are still there

    def test_messages_are_translated(self):
        """The manager of a Vietnamese company reads the checks in Vietnamese (vi.po of the module)."""
        self.env["res.lang"]._activate_lang("vi_VN")
        self.env["ir.module.module"]._load_module_terms(["l10n_vn_tt99_closing"], ["vi_VN"])
        english = self.checks(self.lock_wizard(lang="en_US", **{GLOBAL: D(2026, 12, 31)}))[(GLOBAL, "vn_closing")]
        vietnamese = self.checks(self.lock_wizard(lang="vi_VN", **{GLOBAL: D(2026, 12, 31)}))[(GLOBAL, "vn_closing")]
        self.assertIn("closing entries to 911 and 4212 are missing", english.message)
        self.assertIn("chưa có bút toán kết chuyển sang 911 và 4212", vietnamese.message)
        menu = self.env.ref("l10n_vn_tt99_closing.menu_vn_closing_wizard").with_context(lang="vi_VN")
        self.assertEqual(menu.name, "Bút toán kết chuyển sang 911")
