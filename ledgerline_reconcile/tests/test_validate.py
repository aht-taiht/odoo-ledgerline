# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import D, LedgerlineReconcileCommon


@tagged("post_install", "-at_install")
class TestValidate(LedgerlineReconcileCommon):
    """BR-BK-01..11 / AC-23.x / AC-24.1 / AC-26.1 — every instruction type through the service."""

    def test_match_invoice_exact(self):
        """UC-23: exact amount → invoice paid, transaction reconciled, suspense item replaced."""
        invoice = self._invoice(1000.0)
        st_line = self._st_line(1000.0, label=f"Payment {invoice.name}")
        res = st_line.ledgerline_validate([{"type": "aml", "aml_id": self._term_line(invoice).id}])
        self.assertTrue(res["reconciled"])
        self.assertIn(invoice.name, res["message"])
        self.assertIn(invoice.payment_state, ("paid", "in_payment"))
        _liq, suspense, other = st_line._seek_for_lines()
        self.assertFalse(suspense)
        self.assertEqual(other.account_id, self.receivable)
        self.assertEqual(st_line.partner_id, self.partner_a, "partner taken from the invoice")

    def test_partial_selection_larger(self):
        """BR-BK-04 / AC-23.5: partial 600 of 1,000 → invoice keeps 400 open."""
        invoice = self._invoice(1000.0)
        st_line = self._st_line(600.0)
        aml = self._term_line(invoice)
        preview = st_line.ledgerline_preview([{"type": "aml", "aml_id": aml.id}])
        self.assertTrue(preview["needs_choice"])
        self.assertFalse(preview["can_validate"])
        self.assertIn("partial", preview["options"])
        with self.assertRaises(UserError):
            st_line.ledgerline_validate([{"type": "aml", "aml_id": aml.id}])
        st_line.ledgerline_validate([{"type": "aml", "aml_id": aml.id}, {"type": "partial"}])
        self.assertTrue(st_line.is_reconciled)
        self.assertAlmostEqual(aml.amount_residual, 400.0)
        self.assertEqual(invoice.payment_state, "partial")

    def test_partial_transaction_larger_keeps_suspense(self):
        """Transaction larger than the selection + Partial: the rest stays in suspense (Partially matched)."""
        invoice = self._invoice(1000.0)
        st_line = self._st_line(1500.0)
        st_line.ledgerline_validate([{"type": "aml", "aml_id": self._term_line(invoice).id}, {"type": "partial"}])
        self.assertFalse(st_line.is_reconciled)
        self.assertEqual(st_line._ledgerline_state(), "partial")
        self.assertAlmostEqual(st_line.amount_residual, -500.0)
        self.assertIn(invoice.payment_state, ("paid", "in_payment"))

    def test_allocation_on_item(self):
        """Allocate column: only 300 of the invoice is paid, the rest of the transaction is written off."""
        invoice = self._invoice(1000.0)
        st_line = self._st_line(350.0)
        aml = self._term_line(invoice)
        st_line.ledgerline_validate([
            {"type": "aml", "aml_id": aml.id, "amount": 300.0},
            {"type": "write_off", "account_id": self.revenue.id, "label": "Extra"},
        ])
        self.assertTrue(st_line.is_reconciled)
        self.assertAlmostEqual(aml.amount_residual, 700.0)

    def test_write_off_with_tax(self):
        """BR-BK-05: shortfall 20 written off on an expense account with a purchase tax (tax included)."""
        tax = self.tax_purchase_a  # 15 %
        invoice = self._invoice(1000.0)
        st_line = self._st_line(977.0)
        st_line.ledgerline_validate([
            {"type": "aml", "aml_id": self._term_line(invoice).id},
            {"type": "write_off", "account_id": self.expense.id, "label": "Bank fee", "tax_ids": tax.ids},
        ])
        self.assertTrue(st_line.is_reconciled)
        lines = st_line.move_id.line_ids
        base = lines.filtered(lambda l: l.account_id == self.expense)
        tax_line = lines.filtered("tax_line_id")
        self.assertAlmostEqual(base.balance + tax_line.balance, 23.0)
        self.assertAlmostEqual(base.balance, 20.0)
        self.assertAlmostEqual(tax_line.balance, 3.0)
        self.assertEqual(base.tax_ids, tax)

    def test_keep_open(self):
        """BR-BK-06: customer paid 1,200 for 1,000 → 200 stays open on the receivable."""
        invoice = self._invoice(1000.0)
        st_line = self._st_line(1200.0, partner=self.partner_a)
        preview = st_line.ledgerline_preview([{"type": "aml", "aml_id": self._term_line(invoice).id}])
        self.assertIn("keep_open", preview["options"])
        st_line.ledgerline_validate([{"type": "aml", "aml_id": self._term_line(invoice).id}, {"type": "keep_open"}])
        self.assertTrue(st_line.is_reconciled)
        open_line = st_line.move_id.line_ids.filtered(lambda l: l.account_id == self.receivable and not l.reconciled)
        self.assertAlmostEqual(open_line.amount_residual, -200.0)

    def test_post_to_account_several_lines(self):
        """BR-BK-03: post to account, two lines, the last one balances automatically."""
        st_line = self._st_line(-500.0, label="Office rent")
        st_line.ledgerline_validate([
            {"type": "account", "account_id": self.expense.id, "label": "Rent", "amount": -400.0},
            {"type": "account", "account_id": self.company_data["default_account_expense"].id, "label": "Fees"},
        ])
        self.assertTrue(st_line.is_reconciled)
        expense_lines = st_line.move_id.line_ids.filtered(lambda l: l.account_id == self.expense)
        self.assertAlmostEqual(sum(expense_lines.mapped("balance")), 500.0)

    def test_receivable_payable(self):
        """UC-24: advance booked on the partner's payable account."""
        st_line = self._st_line(-300.0)
        st_line.ledgerline_validate([{"type": "receivable_payable", "partner_id": self.partner_b.id}])
        line = st_line.move_id.line_ids.filtered(lambda l: l.account_id == self.partner_b.property_account_payable_id)
        self.assertAlmostEqual(line.balance, 300.0)
        self.assertEqual(line.partner_id, self.partner_b)

    def test_apply_model_percentage_with_tax_and_activity(self):
        """AC-24.1 / BR-BK-10 / BR-AM-06: Bank fees model, 100 % with 15 % tax, next activity."""
        activity_type = self.env["mail.activity.type"].search([], limit=1)
        model = self.env["account.reconcile.model"].create({
            "name": "Bank fees",
            "next_activity_type_id": activity_type.id,
            "line_ids": [Command.create({"account_id": self.expense.id, "amount_type": "percentage",
                                         "amount_string": "100", "tax_ids": [Command.set(self.tax_purchase_a.ids)],
                                         "label": "Fees"})],
        })
        st_line = self._st_line(-23.0, label="BANK FEE NOV")
        st_line.ledgerline_validate([{"type": "model", "model_id": model.id}])
        self.assertTrue(st_line.is_reconciled)
        base = st_line.move_id.line_ids.filtered(lambda l: l.account_id == self.expense)
        self.assertAlmostEqual(base.balance, 20.0)
        self.assertEqual(base.reconcile_model_id, model)
        self.assertTrue(st_line.move_id.activity_ids)

    def test_apply_model_regex(self):
        """BR-BK-10 regex: amount read from the label; no match → user is asked for the amount."""
        model = self.env["account.reconcile.model"].create({
            "name": "Interest",
            "line_ids": [Command.create({"account_id": self.revenue.id, "amount_type": "regex",
                                         "amount_string": r"INT ([\d,.]+)"})],
        })
        st_line = self._st_line(105.5, label="INTEREST INT 100.50 + BONUS")
        preview = st_line.ledgerline_preview([{"type": "model", "model_id": model.id}])
        self.assertFalse(preview["regex_failed"])
        self.assertAlmostEqual(preview["difference"], 5.0)
        other = self._st_line(50.0, label="NO NUMBER HERE")
        preview = other.ledgerline_preview([{"type": "model", "model_id": model.id}])
        self.assertTrue(preview["regex_failed"])
        other.ledgerline_validate([{"type": "model", "model_id": model.id, "amount": 50.0}])
        self.assertTrue(other.is_reconciled)

    def test_early_payment_discount(self):
        """AC-23.4: 1,000 invoice, 2 % if paid within 10 days, 980 received on day 5."""
        term = self.env["account.payment.term"].create({
            "name": "2/10 net 30", "early_discount": True, "discount_days": 10, "discount_percentage": 2,
            "early_pay_discount_computation": "excluded",
            "line_ids": [Command.create({"value": "percent", "value_amount": 100, "nb_days": 30})],
        })
        invoice = self._invoice(1000.0, payment_term=term, day=D(2026, 10, 1))
        st_line = self._st_line(980.0, day=D(2026, 10, 5))
        aml = self._term_line(invoice)
        preview = st_line.ledgerline_preview([{"type": "aml", "aml_id": aml.id}])
        self.assertIn("early_discount", preview["options"])
        self.assertEqual(preview["choice"], "early_discount", "pre-selected when eligible")
        st_line.ledgerline_validate([{"type": "aml", "aml_id": aml.id}, {"type": "early_discount"}])
        self.assertTrue(st_line.is_reconciled)
        self.assertIn(invoice.payment_state, ("paid", "in_payment"))
        discount = st_line.move_id.line_ids.filtered(
            lambda l: l.account_id == self.company.account_journal_early_pay_discount_loss_account_id)
        self.assertAlmostEqual(discount.balance, 20.0)
        # Too late: no discount offered
        invoice2 = self._invoice(1000.0, payment_term=term, day=D(2026, 10, 1))
        late = self._st_line(980.0, day=D(2026, 10, 25))
        preview = late.ledgerline_preview([{"type": "aml", "aml_id": self._term_line(invoice2).id}])
        self.assertNotIn("early_discount", preview["options"])

    def test_foreign_currency_exchange_difference(self):
        """AC-23.3: invoice at rate 0.5, bank transaction at rate 0.4 → exchange difference by Community."""
        usd = self.setup_other_currency("CHF", rates=[("2026-09-01", 0.5), ("2026-10-01", 0.4)])
        self.assertNotEqual(usd, self.company.currency_id)
        journal = self.bank.copy({"name": "Bank CHF", "code": "BCHF", "currency_id": usd.id})
        invoice = self._invoice(1000.0, currency=usd, day=D(2026, 9, 15))
        aml = self._term_line(invoice)
        self.assertAlmostEqual(aml.balance, 2000.0)
        st_line = self._st_line(1000.0, journal=journal, day=D(2026, 10, 15))
        preview = st_line.ledgerline_preview([{"type": "aml", "aml_id": aml.id}])
        self.assertTrue(preview["can_validate"])
        self.assertAlmostEqual(abs(preview["exchange"]), 500.0, places=2)
        st_line.ledgerline_validate([{"type": "aml", "aml_id": aml.id}])
        self.assertTrue(st_line.is_reconciled)
        self.assertTrue(aml.reconciled)
        exchange = (aml.matched_credit_ids | aml.matched_debit_ids).exchange_move_id
        self.assertTrue(exchange, "Community booked the exchange difference")
        self.assertAlmostEqual(abs(sum(exchange.line_ids.filtered(lambda l: l.account_id == aml.account_id).mapped("balance"))), 500.0)

    def test_undo_restores_ledger(self):
        """AC-26.1: Undo returns every account balance to its state before; reconcile again → same result."""
        invoice = self._invoice(1000.0)
        st_line = self._st_line(980.0)
        before = self._balances()
        instructions = [{"type": "aml", "aml_id": self._term_line(invoice).id},
                        {"type": "write_off", "account_id": self.expense.id}]
        st_line.ledgerline_validate(instructions)
        after = self._balances()
        self.assertNotEqual(before, after)
        st_line.ledgerline_undo()
        self.assertFalse(st_line.is_reconciled)
        self.assertEqual(self._balances(), before)
        self.assertEqual(invoice.payment_state, "not_paid")
        st_line.ledgerline_validate(instructions)
        self.assertEqual(self._balances(), after)

    def test_lock_date_blocks(self):
        """BR-LK-06: transaction dated on or before a lock date → blocked with the lock named."""
        invoice = self._invoice(1000.0, day=D(2026, 9, 1))
        st_line = self._st_line(977.0, day=D(2026, 9, 20))
        aml = self._term_line(invoice)
        # Tax return lock: blocks only when the entry gets taxes (write-off with tax).
        self.company.tax_lock_date = D(2026, 9, 30)
        instructions = [{"type": "aml", "aml_id": aml.id},
                        {"type": "write_off", "account_id": self.expense.id, "tax_ids": self.tax_purchase_a.ids}]
        preview = st_line.ledgerline_preview(instructions)
        self.assertIn("Tax return", preview["lock_message"])
        self.assertFalse(preview["can_validate"])
        with self.assertRaisesRegex(UserError, "lock date"):
            st_line.ledgerline_validate(instructions)
        self.assertTrue(st_line.ledgerline_preview(instructions[:1] + [{"type": "partial"}])["can_validate"])
        # Global lock (Community refuses to set it over unreconciled transactions: simulate an old one).
        self.env.cr.execute("UPDATE res_company SET fiscalyear_lock_date = '2026-09-30' WHERE id = %s", [self.company.id])
        self.company.invalidate_recordset()
        self.assertIn("Global", st_line.ledgerline_get_detail()["lock_message"])
        with self.assertRaisesRegex(UserError, "lock date"):
            st_line.ledgerline_validate([{"type": "aml", "aml_id": aml.id}, {"type": "partial"}])
        self.assertFalse(st_line.is_reconciled)

    def test_reconciled_transaction_is_frozen(self):
        """BR-BK-09: amount/date of a reconciled transaction cannot change; double validate refused."""
        st_line = self._st_line(100.0)
        st_line.ledgerline_validate([{"type": "account", "account_id": self.revenue.id}])
        with self.assertRaisesRegex(UserError, "Undo the reconciliation first"):
            st_line.amount = 120.0
        with self.assertRaisesRegex(UserError, "Undo the reconciliation first"):
            st_line.date = D(2026, 10, 20)
        with self.assertRaisesRegex(UserError, "reconciled by"):
            st_line.ledgerline_validate([{"type": "account", "account_id": self.revenue.id}])

    def test_review_toggle_and_delete(self):
        """UC-26: To review on/off; delete an unreconciled transaction."""
        st_line = self._st_line(10.0)
        st_line.ledgerline_toggle_review()
        self.assertEqual(st_line.move_id.review_state, "todo")
        self.assertEqual(st_line._ledgerline_state(), "to_review")
        st_line.ledgerline_toggle_review()
        self.assertEqual(st_line._ledgerline_state(), "to_reconcile")
        st_line.ledgerline_delete()
        self.assertFalse(st_line.exists())

    def test_set_partner_remember_bank_account(self):
        """F-BK-06: set partner and remember the bank account number."""
        st_line = self._st_line(10.0, account_number="0181 003 456123")
        st_line.ledgerline_set_partner(self.partner_b.id, remember_bank_account=True)
        self.assertEqual(st_line.partner_id, self.partner_b)
        self.assertTrue(self.env["res.partner.bank"].search([
            ("partner_id", "=", self.partner_b.id), ("sanitized_account_number", "=", "0181003456123")]))

    def test_quick_create_and_workspace_load(self):
        """F-BK-09 + left pane: keyset pages, counters, rows."""
        for i in range(5):
            self._st_line(10.0 + i, label=f"Q{i}", day=D(2026, 10, 1 + i))
        row = self.env["account.bank.statement.line"].ledgerline_quick_create(
            {"journal_id": self.bank.id, "date": "2026-10-20", "payment_ref": "Quick", "amount": 42})
        self.assertEqual(row["payment_ref"], "Quick")
        scope = [("journal_id", "=", self.bank.id)]
        res = self.env["account.bank.statement.line"].ledgerline_workspace_load(
            scope + [("is_reconciled", "=", False)], scope, limit=4)
        self.assertEqual(len(res["rows"]), 4)
        self.assertTrue(res["next_cursor"])
        self.assertEqual(res["counts"]["to_reconcile"], 6)
        nxt = self.env["account.bank.statement.line"].ledgerline_workspace_load(
            scope + [("is_reconciled", "=", False)], None, cursor=res["next_cursor"], limit=4)
        self.assertEqual(len(nxt["rows"]), 2)
        self.assertFalse({r["id"] for r in res["rows"]} & {r["id"] for r in nxt["rows"]})
