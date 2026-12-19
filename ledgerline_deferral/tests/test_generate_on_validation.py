# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import RedirectWarning, UserError
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestGenerateOnValidation(LedgerlineDeferralCommon):

    def test_bill_generates_origin_and_period_entries(self):
        """UC-102 / F-DF-03: one origin entry plus one recognition entry per period."""
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.assertEqual(bill.ledgerline_deferral_state, "generated")
        moves = self._deferral_moves(bill)
        self.assertEqual(len(moves), 13)
        origin = moves.filtered(lambda move: move.ledgerline_deferral_role == "origin")
        recognition = moves.filtered(lambda move: move.ledgerline_deferral_role == "recognition")
        self.assertEqual(len(origin), 1)
        self.assertEqual(len(recognition), 12)
        self.assertEqual(origin.date, D(2024, 1, 1))
        self.assertEqual(set(recognition.mapped("date")), {
            D(2024, month, 31) if month in (1, 3, 5, 7, 8, 10, 12)
            else D(2024, month, 30) if month in (4, 6, 9, 11)
            else D(2024, 2, 29)
            for month in range(1, 13)
        })
        original_line = origin.line_ids.filtered(lambda line: line.account_id == self.account_expense)
        deferral_line = origin.line_ids.filtered(lambda line: line.account_id == self.account_prepaid)
        self.assertEqual(original_line.credit, 1200.0)
        self.assertEqual(deferral_line.debit, 1200.0)
        self.assertEqual(original_line.ledgerline_deferral_source_line_id, bill.invoice_line_ids)
        self.assertEqual(deferral_line.ledgerline_deferral_source_line_id, bill.invoice_line_ids)
        self.assertFalse(origin.line_ids.tax_ids)
        self.assertFalse(origin.line_ids.tax_tag_ids)
        self.assertAlmostEqual(sum(recognition.line_ids.filtered(
            lambda line: line.account_id == self.account_expense).mapped("balance")), 1200.0, places=2)
        self.assertEqual(bill.ledgerline_deferral_move_count, 13)
        self.assertTrue(all(move.state == "posted" for move in moves))

    def test_amount_split_and_last_rounding(self):
        bill = self._bill(1000.0, D(2024, 1, 1), D(2024, 3, 31), D(2024, 1, 1))
        recognition = self._deferral_moves(bill, "recognition").sorted("date")
        amounts = [sum(recognition.filtered(lambda move, day=day: move.date == day).line_ids.filtered(
            lambda line: line.account_id == self.account_expense).mapped("balance"))
            for day in recognition.mapped("date")]
        self.assertAlmostEqual(amounts[0], 333.33, places=2)
        self.assertAlmostEqual(amounts[1], 333.33, places=2)
        self.assertAlmostEqual(amounts[2], 333.34, places=2)
        self.assertAlmostEqual(sum(amounts), 1000.0, places=2)

    def test_no_deferral_when_period_is_inside_invoice_month(self):
        bill = self._bill(300.0, D(2024, 1, 1), D(2024, 1, 20), D(2024, 1, 15))
        self.assertEqual(bill.ledgerline_deferral_state, "generated")
        self.assertFalse(self._deferral_moves(bill))
        self.assertTrue(bill.message_ids.filtered(
            lambda message: "was not deferred" in (message.body or "")))

    def test_catch_up_before_document_date(self):
        """Q-DF-01: parts before the document date become one catch-up entry."""
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 3, 10))
        recognition = self._deferral_moves(bill, "recognition")
        catch_up = recognition.filtered(lambda move: move.date == D(2024, 3, 10))
        self.assertEqual(len(catch_up), 1)
        catch_up_amount = sum(catch_up.line_ids.filtered(
            lambda line: line.account_id == self.account_expense).mapped("balance"))
        self.assertAlmostEqual(catch_up_amount, 200.0, places=2)
        self.assertEqual(len(recognition), 11)

    def test_future_entries_are_drafts_posted_on_date(self):
        bill = self._bill(1200.0, D(2027, 1, 1), D(2027, 12, 31), D(2024, 1, 1))
        recognition = self._deferral_moves(bill, "recognition")
        self.assertEqual(len(recognition), 12)
        self.assertTrue(all(move.state == "draft" and move.auto_post == "at_date" for move in recognition))

    def test_future_entries_are_posted_by_the_community_cron_when_due(self):
        """BR-DF-03 / §17.8: the Community auto-post cron posts a recognition entry on its date."""
        bill = self._bill(1200.0, D(2027, 1, 1), D(2027, 12, 31), D(2024, 1, 1))
        recognition = self._deferral_moves(bill, "recognition").sorted("date")
        due, still_future = recognition[0], recognition[-1]
        self.assertEqual((due.state, due.auto_post), ("draft", "at_date"))
        today = fields.Date.context_today(self.env["account.move"])
        due.date = today - datetime.timedelta(days=1)
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", lambda *args, **kwargs: None):
            self.env["account.move"]._autopost_draft_entries()
        self.assertEqual(due.state, "posted")
        self.assertEqual(still_future.state, "draft", "entries dated in the future stay scheduled")

    def test_future_entries_post_immediately_when_configured(self):
        self.company.ledgerline_deferral_future_posting = "now"
        bill = self._bill(1200.0, D(2027, 1, 1), D(2027, 12, 31), D(2024, 1, 1))
        recognition = self._deferral_moves(bill, "recognition")
        self.assertTrue(all(move.state == "posted" and move.auto_post == "no" for move in recognition))

    def test_revenue_bill_generates_credit_schedule(self):
        invoice = self._invoice(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        origin = self._deferral_moves(invoice, "origin")
        revenue_line = origin.line_ids.filtered(lambda line: line.account_id == self.account_revenue)
        deferral_line = origin.line_ids.filtered(
            lambda line: line.account_id == self.account_deferred_revenue)
        self.assertEqual(revenue_line.debit, 1200.0)
        self.assertEqual(deferral_line.credit, 1200.0)
        recognition = self._deferral_moves(invoice, "recognition")
        self.assertEqual(len(recognition), 12)

    def test_account_not_income_or_expense_blocks_posting(self):
        bill = self._bill(
            100.0, D(2024, 1, 1), D(2024, 2, 29), D(2024, 1, 1),
            account=self.company_data["default_account_assets"], post=False)
        with self.assertRaises(UserError):
            bill.action_post()

    def test_missing_configuration_redirects_to_settings(self):
        self.company.write({
            "ledgerline_deferral_expense_journal_id": False,
            "ledgerline_deferral_expense_account_id": False,
        })
        bill = self._bill(100.0, D(2024, 1, 1), D(2024, 2, 29), D(2024, 1, 1), post=False)
        with self.assertRaises(RedirectWarning):
            bill.action_post()

    def test_no_dates_no_deferral_work(self):
        bill = self._bill(100.0, date=D(2024, 1, 1), post=False, with_dates=False)
        bill.action_post()
        self.assertFalse(bill.ledgerline_deferral_state)
        self.assertFalse(self._deferral_moves(bill))
        self.assertEqual(bill.ledgerline_deferral_move_count, 0)

    def test_deferral_dates_cannot_change_on_posted_line(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        with self.assertRaises(UserError):
            bill.invoice_line_ids.write({"ledgerline_deferral_end_date": D(2025, 1, 31)})

    def test_changing_configuration_does_not_change_existing_entries(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        before = self._deferral_moves(bill).sorted("id")
        self.company.ledgerline_deferral_expense_method = "day"
        self.company.ledgerline_deferral_expense_periodicity = "quarter"
        after = self._deferral_moves(bill).sorted("id")
        self.assertEqual(before, after)
        self.assertEqual(len(after), 13)
