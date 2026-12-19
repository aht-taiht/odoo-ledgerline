# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import D, M, ClosingCommon

WIZARD = "l10n_vn_tt99.retained.transfer.wizard"


@tagged("post_install", "-at_install")
class TestRetainedTransfer(ClosingCommon):
    """Appendix II of TT99, account 421: "Đầu kỳ kế toán năm, kết chuyển lợi nhuận sau thuế chưa phân phối năm nay
    sang lợi nhuận sau thuế chưa phân phối năm trước" — Debit 4212 / Credit 4211 for a profit, the reverse for a loss.
    The 2025 profit of the ledger (50 M) was closed to 4212 and not moved."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b01 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b01")

    def wizard(self, day=D(2026, 1, 1), user=None):
        return self.env(user=user or self.accountant)[WIZARD].create({"date": day})

    def moved(self, action):
        move = self.env["account.move"].browse(action["res_id"])
        return move, {line.account_id.code: line.balance for line in move.line_ids}

    def test_the_profit_of_the_previous_year_is_moved_to_4211(self):
        wizard = self.wizard()
        self.assertEqual(wizard.amount, 50 * M)
        move, lines = self.moved(wizard.action_transfer())
        self.assertEqual((move.state, move.date), ("posted", D(2026, 1, 1)))
        self.assertEqual(lines, {"4212": 50 * M, "4211": -50 * M})
        payload = self.payload(self.b01, self.as_of("2026-12-31"))
        self.assertNotIn("retained_not_transferred", {w["type"] for w in payload["warnings"]})
        self.assertEqual(self.value(payload, "B01_420a"), 50 * M)

    def test_run_later_in_the_year_it_still_moves_only_the_previous_years(self):
        """The result of 2026 is not on 4212 yet (not closed); a 2026 closing must not be moved either."""
        self.env["l10n_vn_tt99.closing.wizard"].with_user(self.accountant).create(
            {"date_from": D(2026, 1, 1), "date_to": D(2026, 6, 30)}).action_close()
        self.assertEqual(self.wizard(D(2026, 7, 1)).amount, 50 * M)

    def test_a_second_run_has_nothing_left_to_move(self):
        self.wizard().action_transfer()
        wizard = self.wizard()
        self.assertEqual(wizard.amount, 0)
        with self.assertRaises(UserError):
            wizard.action_transfer()

    def test_a_loss_is_moved_the_other_way(self):
        self.entry("2025-12-31", ("4212", 80, 0), ("911", 0, 80))    # 2025 ends on a loss of 30
        wizard = self.wizard()
        self.assertEqual(wizard.amount, -30 * M)
        _move, lines = self.moved(wizard.action_transfer())
        self.assertEqual(lines, {"4211": 30 * M, "4212": -30 * M})

    def test_a_locked_date_is_refused(self):
        self.company.fiscalyear_lock_date = D(2026, 1, 31)
        with self.assertRaises(UserError):
            self.wizard().action_transfer()

    def test_the_readonly_user_may_not(self):
        self.wizard(user=self.manager)
        with self.assertRaises(AccessError):
            self.wizard(user=self.readonly)

    @freeze_time("2026-05-10")
    def test_default_date_is_the_start_of_the_fiscal_year(self):
        form = Form(self.env(user=self.accountant)[WIZARD])
        self.assertEqual(form.date, D(2026, 1, 1))
        self.assertEqual(form.journal_id.type, "general")

    def test_menu_opens_the_wizard(self):
        action = self.env.ref("l10n_vn_tt99_closing.action_vn_retained_transfer_wizard")
        self.assertEqual((action.res_model, action.target), (WIZARD, "new"))
