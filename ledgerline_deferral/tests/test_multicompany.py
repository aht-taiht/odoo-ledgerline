# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferralMultiCompany(LedgerlineDeferralCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_b_data = cls.setup_other_company(name="Ledgerline Company B")
        cls.company_b = cls.company_b_data["company"]
        cls.company_b.write({
            "ledgerline_deferral_expense_journal_id": cls.company_b_data["default_journal_misc"].id,
            "ledgerline_deferral_expense_account_id": cls.company_b_data["default_account_deferred_expense"].id,
            "ledgerline_deferral_revenue_journal_id": cls.company_b_data["default_journal_misc"].id,
            "ledgerline_deferral_revenue_account_id": cls.company_b_data["default_account_deferred_revenue"].id,
        })

    def test_batch_company_rule(self):
        batch_a = self.env["ledgerline.deferral.batch"].create({
            "company_id": self.company.id, "kind": "expense", "date": D(2024, 6, 30)})
        batch_b = self.env["ledgerline.deferral.batch"].with_company(self.company_b).with_context(
            allowed_company_ids=[self.company_b.id]).create({
                "company_id": self.company_b.id, "kind": "expense", "date": D(2024, 6, 30)})
        visible = self.env["ledgerline.deferral.batch"].with_user(self.manager).with_context(
            allowed_company_ids=[self.company.id]).search([])
        self.assertIn(batch_a, visible)
        self.assertNotIn(batch_b, visible)

    def _bill_b(self, amount=2400.0):
        return self.env["account.move"].with_company(self.company_b).with_context(
            allowed_company_ids=[self.company_b.id]).create({
            "move_type": "in_invoice",
            "partner_id": self.partner_a.id,
            "invoice_date": D(2024, 1, 1),
            "date": D(2024, 1, 1),
            "journal_id": self.company_b_data["default_journal_purchase"].id,
            "invoice_line_ids": [(0, 0, {
                "name": "Service B",
                "account_id": self.company_b_data["default_account_expense"].id,
                "quantity": 1.0,
                "price_unit": amount,
                "tax_ids": [(5, 0, 0)],
                "ledgerline_deferral_start_date": D(2024, 1, 1),
                "ledgerline_deferral_end_date": D(2024, 12, 31),
            })],
        })

    def test_report_only_counts_allowed_companies(self):
        """BR-MC-01: the deferred report is limited to the companies the user may use."""
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        bill_b = self._bill_b()
        bill_b.action_post()
        self.assertEqual(bill_b.ledgerline_deferral_state, "generated")
        report = self.env.ref("ledgerline_deferral.report_deferred_expense")
        options = {"period": {"preset": "custom", "date_from": "2024-01-01", "date_to": "2024-06-30"}}
        payload = report.with_user(self.manager).with_context(
            allowed_company_ids=[self.company.id]).ledgerline_get_report(options)
        self.assertEqual(payload["options"]["company_ids"], [self.company.id])
        total = sum(line["v"][4] for line in payload["lines"] if line["kind"] == "account")
        self.assertAlmostEqual(total, 1200.0, places=2)

    def test_generation_uses_the_invoice_company(self):
        bill = self.env["account.move"].with_company(self.company_b).with_context(
            allowed_company_ids=[self.company_b.id]).create({
            "move_type": "in_invoice",
            "partner_id": self.partner_a.id,
            "invoice_date": D(2024, 1, 1),
            "date": D(2024, 1, 1),
            "journal_id": self.company_b_data["default_journal_purchase"].id,
            "invoice_line_ids": [(0, 0, {
                "name": "Service",
                "account_id": self.company_b_data["default_account_expense"].id,
                "quantity": 1.0,
                "price_unit": 1200.0,
                "tax_ids": [(5, 0, 0)],
                "ledgerline_deferral_start_date": D(2024, 1, 1),
                "ledgerline_deferral_end_date": D(2024, 12, 31),
            })],
        })
        bill.action_post()
        self.assertEqual(bill.ledgerline_deferral_state, "generated")
        moves = self.env["account.move"].with_context(
            allowed_company_ids=[self.company_b.id]).search([
                ("ledgerline_deferral_origin_move_id", "=", bill.id)])
        self.assertEqual(len(moves), 13)
        self.assertTrue(all(move.company_id == self.company_b for move in moves))
