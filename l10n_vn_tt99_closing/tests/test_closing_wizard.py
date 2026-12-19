# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import D, M, ClosingCommon

WIZARD = "l10n_vn_tt99.closing.wizard"


@tagged("post_install", "-at_install")
class TestClosingWizard(ClosingCommon):
    """The end-of-period closing entries: income and expense accounts to 911, then the result of 911 to 4212."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b02 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b02")
        cls.b01 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b01")

    def wizard(self, date_from, date_to, user=None):
        return self.env(user=user or self.accountant)[WIZARD].create({"date_from": date_from, "date_to": date_to})

    def balance(self, code, date_from="2026-01-01", date_to="2026-12-31"):
        """Net movement (debit - credit) of an account in a period, closing entries included."""
        lines = self.env["account.move.line"].search([
            ("company_id", "=", self.company.id), ("parent_state", "=", "posted"), ("account_id.code", "=", code),
            ("date", ">=", date_from), ("date", "<=", date_to)])
        return sum(lines.mapped("balance"))

    def preview(self, wizard):
        return {line.account_id.code: line.balance for line in wizard.line_ids}

    # -- preview ------------------------------------------------------------
    def test_preview_lists_the_accounts_with_a_balance_and_the_result(self):
        wizard = self.wizard(D(2026, 1, 1), D(2026, 12, 31))
        self.assertEqual(self.preview(wizard), {"511": -300 * M, "632": 180 * M, "642": 20 * M, "635": 5 * M, "711": -2 * M})
        self.assertEqual(wizard.result, 97 * M)   # profit: 300 + 2 - 180 - 20 - 5

    def test_preview_stops_at_the_period(self):
        """Only the movement inside the period is closed (April 2026: salaries 20)."""
        wizard = self.wizard(D(2026, 4, 1), D(2026, 4, 30))
        self.assertEqual(self.preview(wizard), {"642": 20 * M})
        self.assertEqual(wizard.result, -20 * M)

    def test_draft_entries_of_the_period_are_counted(self):
        self.env["account.move"].create({
            "move_type": "entry", "journal_id": self.journal.id, "date": "2026-04-20",
            "line_ids": [(0, 0, {"account_id": self.account("642").id, "debit": 1}),
                         (0, 0, {"account_id": self.account("112").id, "credit": 1})]})
        self.assertEqual(self.wizard(D(2026, 4, 1), D(2026, 4, 30)).draft_count, 1)
        self.assertEqual(self.wizard(D(2026, 5, 1), D(2026, 5, 31)).draft_count, 0)

    # -- posting ------------------------------------------------------------
    def test_closing_the_year_posts_one_balanced_entry(self):
        wizard = self.wizard(D(2026, 1, 1), D(2026, 12, 31))
        action = wizard.action_close()
        move = self.env["account.move"].browse(action["res_id"])
        self.assertEqual((action["res_model"], move.state, move.date), ("account.move", "posted", D(2026, 12, 31)))
        self.assertEqual(move.journal_id.type, "general")
        self.assertEqual(move.amount_total, 302 * M + 205 * M + 97 * M)
        for code in ("511", "632", "642", "635", "711", "911"):
            self.assertEqual(self.balance(code), 0, code)
        self.assertEqual(self.balance("4212"), -97 * M)   # credit: the profit of 2026

    def test_every_account_is_closed_against_its_own_911_line(self):
        """One 911 line per closed account, so the books of 911 show the counterpart of each (511, 632...)."""
        move = self.env["account.move"].browse(self.wizard(D(2026, 1, 1), D(2026, 12, 31)).action_close()["res_id"])
        lines = move.line_ids.filtered(lambda l: l.account_id.code == "911")
        self.assertEqual(len(lines), 5 + 1)   # five accounts + the result to 4212
        self.assertEqual(sorted(lines.mapped("name"))[:2], ["Closing 511 to 911", "Closing 632 to 911"])

    def test_revenue_deductions_are_closed_to_511_not_to_911(self):
        """Appendix II of TT99, account 521: at the end of the period the deductions are moved to 511 (Debit 511 /
        Credit 521); 911 receives the net revenue of 511, and no 521 line."""
        self.entry("2026-08-01", ("521", 10, 0), ("1311", 0, 10, self.partner_b))
        b02_before = self.payload(self.b02, self.year_options(2026))
        move = self.env["account.move"].browse(self.wizard(D(2026, 1, 1), D(2026, 12, 31)).action_close()["res_id"])
        on_511 = move.line_ids.filtered(lambda l: l.account_id.code == "511")
        self.assertEqual(sorted(on_511.mapped("balance")), [10 * M, 290 * M])
        self.assertEqual(move.line_ids.filtered(lambda l: l.account_id.code == "521").balance, -10 * M)
        to_911 = move.line_ids.filtered(lambda l: l.account_id.code == "911" and l.name == "Closing 511 to 911")
        self.assertEqual(to_911.balance, -290 * M)
        self.assertFalse(move.line_ids.filtered(lambda l: l.account_id.code == "911" and "521" in (l.name or "")))
        for code in ("511", "521", "911"):
            self.assertEqual(self.balance(code), 0, code)
        b02 = self.payload(self.b02, self.year_options(2026))
        for code in ("B02_01", "B02_02", "B02_10", "B02_60"):
            self.assertEqual(self.value(b02, code), self.value(b02_before, code), code)
        self.assertEqual(self.value(b02, "B02_02"), 10 * M)

    def test_statements_do_not_move_when_the_year_is_closed(self):
        """BR-VN-06: B02 leaves the closing entries out; B01 stays balanced and the profit sits on 4212."""
        year = self.year_options(2026)
        before = self.payload(self.b02, year)
        self.wizard(D(2026, 1, 1), D(2026, 12, 31)).action_close()
        after = self.payload(self.b02, year)
        for code in ("B02_01", "B02_11", "B02_50", "B02_60"):
            self.assertEqual(self.value(after, code, "balance"), self.value(before, code, "balance"), code)
        self.assertEqual(self.value(after, "B02_60", "balance"), 97 * M)
        balance_sheet = self.payload(self.b01, self.as_of("2026-12-31"))
        self.assertEqual(self.value(balance_sheet, "B01_280"), self.value(balance_sheet, "B01_440"))

    def test_loss_goes_to_the_debit_of_4212(self):
        self.wizard(D(2026, 4, 1), D(2026, 4, 30)).action_close()
        self.assertEqual(self.balance("4212", "2026-04-01", "2026-04-30"), 20 * M)
        self.assertEqual(self.balance("911", "2026-04-01", "2026-04-30"), 0)
        self.assertEqual(self.balance("511"), -300 * M)   # February is not touched

    def test_closing_twice_has_nothing_left_to_close(self):
        self.wizard(D(2026, 1, 1), D(2026, 12, 31)).action_close()
        again = self.wizard(D(2026, 1, 1), D(2026, 12, 31))
        self.assertFalse(again.line_ids)
        with self.assertRaisesRegex(UserError, "Nothing to close"):
            again.action_close()

    def test_result_left_on_911_is_moved_on(self):
        """911 already holds the profit (closing by hand up to 911): only the last step is posted."""
        e = self.entry
        e("2026-12-31", ("511", 300, 0), ("911", 0, 300))
        e("2026-12-31", ("711", 2, 0), ("911", 0, 2))
        e("2026-12-31", ("911", 205, 0), ("632", 0, 180), ("642", 0, 20), ("635", 0, 5))
        wizard = self.wizard(D(2026, 1, 1), D(2026, 12, 31))
        self.assertFalse(wizard.line_ids)
        self.assertEqual(wizard.result, 97 * M)
        wizard.action_close()
        self.assertEqual((self.balance("911"), self.balance("4212")), (0, -97 * M))

    def test_a_locked_period_cannot_be_closed(self):
        self.company.fiscalyear_lock_date = D(2026, 12, 31)
        with self.assertRaises(UserError):
            self.wizard(D(2026, 1, 1), D(2026, 12, 31)).action_close()

    # -- who, which company, which dates ------------------------------------
    def test_accountant_and_manager_may_close_the_readonly_user_may_not(self):
        self.wizard(D(2026, 4, 1), D(2026, 4, 30), user=self.manager)
        self.wizard(D(2026, 4, 1), D(2026, 4, 30), user=self.accountant)
        with self.assertRaises(AccessError):
            self.wizard(D(2026, 4, 1), D(2026, 4, 30), user=self.readonly)

    def test_one_user_does_not_see_the_wizard_of_another(self):
        wizard = self.wizard(D(2026, 4, 1), D(2026, 4, 30), user=self.accountant)
        self.assertFalse(self.env(user=self.manager)[WIZARD].search([("id", "=", wizard.id)]))

    def test_company_without_911_is_told_which_account_is_missing(self):
        other = self.setup_other_company(name="No VN chart")["company"]
        other.chart_template = False
        user = self.create_user("vn_close_other", "account.group_account_user", company=other)
        wizard = self.env(user=user, context={"allowed_company_ids": other.ids})[WIZARD].create(
            {"date_from": D(2026, 4, 1), "date_to": D(2026, 4, 30)})
        with self.assertRaisesRegex(UserError, "911"):
            wizard.action_close()

    def test_a_company_the_user_does_not_work_for_cannot_be_closed(self):
        """The company of the wizard is read-only on screen, not through the API: the access rules decide."""
        other = self.setup_other_company(name="Somebody else")["company"]
        self.entry("2026-04-12", ("642", 7, 0), ("112", 0, 7), company=self.company)
        with self.assertRaises(AccessError):
            self.env(user=self.accountant)[WIZARD].create({
                "company_id": other.id, "date_from": D(2026, 4, 1), "date_to": D(2026, 4, 30)}).action_close()
        self.assertEqual(self.balance("642", "2026-04-01", "2026-04-30"), 27 * M)   # this company is untouched

    @freeze_time("2026-05-10")
    def test_default_period_is_the_previous_month(self):
        form = Form(self.env(user=self.accountant)[WIZARD])
        self.assertEqual((form.date_from, form.date_to), (D(2026, 4, 1), D(2026, 4, 30)))
        self.assertEqual(form.journal_id.type, "general")

    def test_the_period_must_be_in_order(self):
        with self.assertRaises(UserError):
            self.wizard(D(2026, 5, 1), D(2026, 4, 1))

    def test_menu_opens_the_wizard(self):
        action = self.env.ref("l10n_vn_tt99_closing.action_vn_closing_wizard")
        self.assertEqual((action.res_model, action.target), (WIZARD, "new"))
        self.assertTrue(self.env.ref("l10n_vn_tt99_closing.menu_vn_closing_wizard").action == action)
