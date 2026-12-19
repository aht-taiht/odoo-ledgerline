# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferralQueryCount(LedgerlineDeferralCommon):

    def test_validation_of_a_document_without_dates_adds_no_query(self):
        """§17.10: the hot posting path only filters loaded lines in memory."""
        bill = self._bill(100.0, date=D(2024, 1, 1), post=False, with_dates=False)
        _ = bill._ledgerline_deferral_lines()  # warm the x2many recordset
        self.company._ledgerline_deferral_get_config("expense")
        with self.assertQueryCount(0, flush=False):
            bill._ledgerline_deferral_validate()

    def test_posting_without_dates_creates_no_deferral_entry(self):
        bill = self._bill(100.0, date=D(2024, 1, 1), post=False, with_dates=False)
        bill.action_post()
        self.assertFalse(bill.ledgerline_deferral_state)
        self.assertFalse(self.env["account.move"].search([
            ("ledgerline_deferral_origin_move_id", "=", bill.id)]))
