# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferralSecurity(LedgerlineDeferralCommon):

    def test_readonly_cannot_create_batch(self):
        with self.assertRaises(AccessError):
            self.env["ledgerline.deferral.batch"].with_user(self.readonly).create({
                "company_id": self.company.id, "kind": "expense", "date": D(2024, 6, 30)})

    def test_readonly_can_read_batch(self):
        batch = self.env["ledgerline.deferral.batch"].create({
            "company_id": self.company.id, "kind": "expense", "date": D(2024, 6, 30)})
        self.assertEqual(batch.with_user(self.readonly).name, batch.name)

    def test_manager_can_create_batch(self):
        batch = self.env["ledgerline.deferral.batch"].with_user(self.manager).create({
            "company_id": self.company.id, "kind": "expense", "date": D(2024, 6, 30)})
        self.assertTrue(batch)

    def test_invoicing_user_can_defer_a_bill(self):
        """Invoicing posts and generates its deferral entries without sudo."""
        bill = self.env["account.move"].with_user(self.invoicing).with_company(self.company).create({
            "move_type": "in_invoice",
            "partner_id": self.partner_a.id,
            "invoice_date": D(2024, 1, 1),
            "date": D(2024, 1, 1),
            "journal_id": self.journal_purchase.id,
            "invoice_line_ids": [(0, 0, {
                "name": "Service",
                "account_id": self.account_expense.id,
                "quantity": 1.0,
                "price_unit": 1200.0,
                "tax_ids": [(5, 0, 0)],
                "ledgerline_deferral_start_date": D(2024, 1, 1),
                "ledgerline_deferral_end_date": D(2024, 12, 31),
            })],
        })
        bill.action_post()
        self.assertEqual(bill.ledgerline_deferral_state, "generated")
        self.assertEqual(len(self._deferral_moves(bill)), 13)

    def test_retry_requires_account_user(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        bill.ledgerline_deferral_state = "failed"
        with self.assertRaises(AccessError):
            bill.with_user(self.readonly).action_ledgerline_retry_deferral()
