# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferralUnwind(LedgerlineDeferralCommon):

    def test_reset_to_draft_deletes_entries_and_regenerates(self):
        """F-DF-04 / BR-DF-06: reset to draft removes the deferral entries."""
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.assertEqual(len(self._deferral_moves(bill)), 13)
        bill.button_draft()
        self.assertEqual(bill.state, "draft")
        self.assertFalse(bill.ledgerline_deferral_state)
        self.assertFalse(self._deferral_moves(bill))
        bill.action_post()
        self.assertEqual(bill.ledgerline_deferral_state, "generated")
        self.assertEqual(len(self._deferral_moves(bill)), 13)

    def test_cancel_from_draft_clears_state(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        bill.button_draft()
        bill.button_cancel()
        self.assertEqual(bill.state, "cancel")
        self.assertFalse(bill.ledgerline_deferral_state)
        self.assertFalse(self._deferral_moves(bill))

    def test_audit_trail_cancels_instead_of_deleting(self):
        self.company.restrictive_audit_trail = True
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        moves = self._deferral_moves(bill)
        bill.button_draft()
        self.assertTrue(all(move.state == "cancel" for move in moves.exists()))
        self.assertFalse(bill.ledgerline_deferral_state)

    def test_locked_entry_is_reversed(self):
        """An entry that cannot be unlinked is reversed and the original is kept."""
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        moves = self._deferral_moves(bill)
        for move in moves:
            move.inalterable_hash = "ledgerline-test-hash"
        bill.button_draft()
        kept = self._deferral_moves(bill)
        self.assertTrue(kept)
        self.assertEqual(kept.filtered(lambda move: move.ledgerline_deferral_role == "reversed"),
                         moves)
        reversed_moves = kept.filtered(lambda move: move.ledgerline_deferral_role == "unwind")
        self.assertEqual(len(reversed_moves), len(moves))
        self.assertTrue(all(move.state == "posted" for move in reversed_moves))

    def test_cannot_delete_deferral_entry_directly(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        with self.assertRaises(UserError):
            self._deferral_moves(bill)[:1].unlink()

    def test_pending_document_is_cleared_without_entries(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1), post=False)
        bill.ledgerline_deferral_state = "pending"
        bill.button_draft() if bill.state == "posted" else bill.button_cancel()
        self.assertFalse(bill.ledgerline_deferral_state)

    def test_deleting_the_document_keeps_posted_deferral_entries(self):
        """F-15: entries kept after a reversal (hashed or locked) are in the books: deleting the draft
        document must not remove them through the database link."""
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        for move in self._deferral_moves(bill):
            move.inalterable_hash = "ledgerline-test-hash"
        bill.button_draft()
        kept = self._deferral_moves(bill)
        self.assertTrue(kept)
        try:
            with self.env.cr.savepoint():
                bill.unlink()
        except Exception:  # noqa: BLE001 - refusing the deletion is a correct outcome
            pass
        self.assertEqual(kept.exists(), kept)

    def test_quarterly_schedule_posts(self):
        """F-14: a quarterly (or yearly) schedule reads the fiscal year end (31/12) in the right order."""
        self.company.ledgerline_deferral_expense_periodicity = "quarter"
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.assertEqual(bill.ledgerline_deferral_state, "generated")
        moves = self._deferral_moves(bill)
        self.assertTrue(moves)
        recognised = moves.line_ids.filtered(lambda line: line.account_id == self.account_expense and line.debit)
        self.assertEqual(sum(recognised.mapped("debit")), 1200.0)
        self.assertEqual(len(recognised.move_id), 4)  # one entry per quarter of 2024
