# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestManualBatch(LedgerlineDeferralCommon):

    def setUp(self):
        super().setUp()
        self.company.ledgerline_deferral_expense_mode = "manual"

    def test_manual_mode_does_not_generate_on_validation(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.assertFalse(bill.ledgerline_deferral_state)
        self.assertFalse(self._deferral_moves(bill))

    def test_generate_period_end_entry_and_reversal(self):
        """F-DF-05 / UC-103: one grouped entry at the report date plus a first-day reversal."""
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        wizard = self._wizard(date=D(2024, 6, 30), date_from=D(2024, 6, 1))
        self.assertAlmostEqual(wizard.amount_total, 600.0, places=2)
        self.assertEqual(wizard.source_line_count, 1)
        self.assertFalse(wizard.lock_message)
        wizard.action_generate()
        batch = self.env["ledgerline.deferral.batch"].search([
            ("company_id", "=", self.company.id), ("kind", "=", "expense"),
            ("date", "=", D(2024, 6, 30)), ("state", "=", "active")])
        self.assertEqual(len(batch), 1)
        self.assertAlmostEqual(batch.amount_total, 600.0, places=2)
        self.assertEqual(batch.move_id.date, D(2024, 6, 30))
        self.assertEqual(batch.reversal_move_id.date, D(2024, 7, 1))
        self.assertEqual(batch.move_id.ledgerline_deferral_role, "period")
        self.assertEqual(batch.reversal_move_id.ledgerline_deferral_role, "period_reversal")
        period_expense = batch.move_id.line_ids.filtered(
            lambda line: line.account_id == self.account_expense)
        period_prepaid = batch.move_id.line_ids.filtered(
            lambda line: line.account_id == self.account_prepaid)
        self.assertEqual(period_expense.credit, 600.0)
        self.assertEqual(period_prepaid.debit, 600.0)
        self.assertEqual(batch.reversal_move_id.state, "posted")

    def test_generate_refuses_to_replace_without_confirmation(self):
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self._wizard(date=D(2024, 6, 30)).action_generate()
        second = self._wizard(date=D(2024, 6, 30))
        self.assertTrue(second.existing_batch_id)
        with self.assertRaises(UserError):
            second.action_generate()

    def test_replace_existing_entry(self):
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self._wizard(date=D(2024, 6, 30)).action_generate()
        old_batch = self.env["ledgerline.deferral.batch"].search([
            ("date", "=", D(2024, 6, 30)), ("state", "=", "active")])
        second = self._wizard(date=D(2024, 6, 30))
        second.replace_existing = True
        second.action_generate()
        old_batch.invalidate_recordset()
        self.assertEqual(old_batch.state, "replaced")
        active = self.env["ledgerline.deferral.batch"].search([
            ("date", "=", D(2024, 6, 30)), ("state", "=", "active")])
        self.assertEqual(len(active), 1)
        self.assertNotEqual(active, old_batch)

    def test_lock_date_blocks_generation(self):
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.company.hard_lock_date = D(2024, 6, 30)
        wizard = self._wizard(date=D(2024, 6, 30))
        self.assertTrue(wizard.lock_message)
        with self.assertRaises(UserError):
            wizard.action_generate()

    def test_generated_documents_are_not_grouped_again(self):
        self.company.ledgerline_deferral_expense_mode = "on_validation"
        generated = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.assertEqual(generated.ledgerline_deferral_state, "generated")
        self.company.ledgerline_deferral_expense_mode = "manual"
        self._bill(2400.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        wizard = self._wizard(date=D(2024, 6, 30))
        self.assertEqual(wizard.source_line_count, 1)
        self.assertAlmostEqual(wizard.amount_total, 1200.0, places=2)

    def test_only_manager_can_use_the_wizard(self):
        with self.assertRaises(AccessError):
            self.env["ledgerline.deferral.generate.wizard"].with_user(self.readonly).create({
                "kind": "expense", "date": D(2024, 6, 30)})

    def test_active_batch_is_unique_per_kind_and_date(self):
        """The partial unique index keeps one active batch per company/kind/date."""
        batch = self.env["ledgerline.deferral.batch"].create({
            "company_id": self.company.id, "kind": "expense", "date": D(2024, 6, 30)})
        self.assertTrue(batch)
        self.env.cr.execute(
            "SELECT indexdef FROM pg_indexes WHERE tablename = %s",
            ["ledgerline_deferral_batch"])
        definitions = " ".join(row[0] for row in self.env.cr.fetchall())
        self.assertIn("state", definitions)
        self.assertIn("active", definitions)
        self.assertIn("UNIQUE", definitions)
