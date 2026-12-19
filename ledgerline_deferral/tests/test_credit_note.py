# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferralCreditNote(LedgerlineDeferralCommon):

    def _refund(self, amount=1200.0, start=D(2024, 1, 1), end=D(2024, 12, 31), date=D(2024, 6, 30)):
        return self.env["account.move"].with_company(self.company).create({
            "move_type": "in_refund",
            "partner_id": self.partner_a.id,
            "invoice_date": date,
            "date": date,
            "journal_id": self.journal_purchase.id,
            "invoice_line_ids": [Command.create({
                "name": "Service refund",
                "account_id": self.account_expense.id,
                "quantity": 1.0,
                "price_unit": amount,
                "tax_ids": [Command.clear()],
                "ledgerline_deferral_start_date": start,
                "ledgerline_deferral_end_date": end,
            })],
        })

    def test_credit_note_has_its_own_reverse_schedule(self):
        """Q-DF-02: the credit note never rewrites the original schedule."""
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        bill_moves = self._deferral_moves(bill)
        self.assertEqual(len(bill_moves), 13)
        refund = self._refund(date=D(2024, 6, 30))
        refund.action_post()
        self.assertEqual(refund.ledgerline_deferral_state, "generated")
        refund_moves = self._deferral_moves(refund)
        self.assertEqual(len(refund_moves), 1 + 7)  # origin + Jul..Dec + catch-up Jun
        self.assertEqual(bill_moves, self._deferral_moves(bill))
        prepaid = self.env["account.move.line"].search([
            ("account_id", "=", self.account_prepaid.id),
            ("parent_state", "=", "posted"),
        ])
        self.assertEqual(round(sum(prepaid.mapped("balance")), 2), 0.0)

    def test_credit_note_catch_up_is_negative(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.assertEqual(bill.ledgerline_deferral_state, "generated")
        refund = self._refund(date=D(2024, 6, 30))
        refund.action_post()
        origin = self._deferral_moves(refund, "origin")
        expense_line = origin.line_ids.filtered(lambda line: line.account_id == self.account_expense)
        prepaid_line = origin.line_ids.filtered(lambda line: line.account_id == self.account_prepaid)
        self.assertEqual(expense_line.debit, 1200.0)
        self.assertEqual(prepaid_line.credit, 1200.0)
        catch_up = self._deferral_moves(refund, "recognition").filtered(
            lambda move: move.date == D(2024, 6, 30))
        catch_up_amount = sum(catch_up.line_ids.filtered(
            lambda line: line.account_id == self.account_expense).mapped("balance"))
        self.assertAlmostEqual(catch_up_amount, -600.0, places=2)
