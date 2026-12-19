# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferralAsync(LedgerlineDeferralCommon):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_int("ledgerline_deferral.sync_move_limit", 1)

    def test_bulk_validation_goes_through_cron(self):
        bills = self.env["account.move"]
        for _index in range(3):
            bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1), post=False)
            bills |= bill
            bill.action_post()
        self.assertTrue(all(bill.ledgerline_deferral_state == "pending" for bill in bills))
        self.assertFalse(bills.mapped("ledgerline_deferral_move_ids"))
        self.env["account.move"]._ledgerline_cron_generate_deferrals()
        self.assertTrue(all(bill.ledgerline_deferral_state == "generated" for bill in bills))
        self.assertEqual(sum(len(self._deferral_moves(bill)) for bill in bills), 39)
        self.env["account.move"]._ledgerline_cron_generate_deferrals()
        self.assertEqual(sum(len(self._deferral_moves(bill)) for bill in bills), 39)

    def test_one_failing_document_does_not_stop_the_batch(self):
        first = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1), post=False)
        second = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1), post=False)
        for bill in (first, second):
            bill.action_post()
        self.assertEqual(first.ledgerline_deferral_state, "pending")
        self.assertEqual(second.ledgerline_deferral_state, "pending")
        original = type(first)._ledgerline_deferral_create_entries

        def failing(record):
            if record == first:
                raise UserError("simulated failure")
            return original(record)

        with patch.object(type(first), "_ledgerline_deferral_create_entries", failing):
            self.env["account.move"]._ledgerline_cron_generate_deferrals()
        self.assertEqual(first.ledgerline_deferral_state, "failed")
        self.assertEqual(second.ledgerline_deferral_state, "generated")

    def test_retry_moves_failed_document_back_to_pending(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        bill.ledgerline_deferral_state = "failed"
        bill.action_ledgerline_retry_deferral()
        self.assertEqual(bill.ledgerline_deferral_state, "pending")
