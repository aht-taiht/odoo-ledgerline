# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.addons.ledgerline_reconcile.services.automatch import AutoMatcher
from odoo.tests import tagged

from .common import D, LedgerlineReconcileCommon


def no_commit(_processed):
    return None


@tagged("post_install", "-at_install")
class TestAutomatch(LedgerlineReconcileCommon):
    """BR-AM-01..07, AC-25.1..4: steps, idempotence, savepoint, time budget, cron, notifications."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fee_model = cls.env["account.reconcile.model"].create({
            "name": "Bank fees", "trigger": "auto_reconcile", "match_label": "contains", "match_label_param": "FEE",
            "match_journal_ids": [Command.set(cls.bank.ids)],
            "line_ids": [Command.create({"account_id": cls.expense.id, "amount_type": "percentage",
                                         "amount_string": "100"})],
        })

    def _run(self, trigger="manual", **kwargs):
        Run = self.env["ledgerline.automatch.run"]
        run = Run._ledgerline_launch(trigger, journals=self.bank, **kwargs)
        run._ledgerline_process(commit=no_commit)
        return run

    def test_steps(self):
        """BR-AM-02: partner by name + number in label, pending payment, model, suggestions, To review skipped."""
        inv1 = self._invoice(1000.0, partner=self.partner_a)
        st1 = self._st_line(1000.0, label=f"CK TT HD {inv1.name}", partner_name=self.partner_a.name.upper())
        payment = self.env["account.payment"].create({
            "amount": 250.0, "payment_type": "inbound", "partner_type": "customer",
            "partner_id": self.partner_b.id, "journal_id": self.bank.id, "date": D(2026, 10, 2),
        })
        payment.action_post()
        st2 = self._st_line(250.0, label="Deposit", partner=self.partner_b)
        inv3 = self._invoice(400.0, partner=self.partner_a)
        st3 = self._st_line(300.0, label=f"Part {inv3.name}")
        st4 = self._st_line(-15.0, label="MONTHLY FEE")
        inv5a = self._invoice(77.0, partner=self.partner_b)
        inv5b = self._invoice(77.0, partner=self.partner_b)
        st5 = self._st_line(77.0, label="Transfer", partner=self.partner_b)
        st6 = self._st_line(1000.0, label=f"CK TT HD {inv1.name}")
        st6.ledgerline_toggle_review()

        run = self._run()
        self.assertEqual(run.state, "done")
        self.assertTrue(st1.is_reconciled)
        self.assertEqual(st1.partner_id, self.partner_a, "partner found from the name")
        self.assertTrue(st2.is_reconciled, "pending payment matched")
        self.assertFalse(st3.is_reconciled)
        self.assertEqual(st3.ledgerline_suggestion_ids.confidence, "medium")
        self.assertIn("amount_diff", st3.ledgerline_suggestion_ids.reason_codes)
        self.assertTrue(st4.is_reconciled, "automatic model")
        self.assertEqual(st4.move_id.line_ids.filtered(lambda l: l.account_id == self.expense).reconcile_model_id,
                         self.fee_model)
        self.assertFalse(st5.is_reconciled, "AC-25.4: two invoices with the same amount: suggestion only")
        self.assertTrue(st5.ledgerline_suggestion_ids)
        self.assertIn(st5.ledgerline_suggestion_ids.move_line_ids.move_id, inv5a | inv5b)
        self.assertFalse(st6.is_reconciled, "To review excluded")
        self.assertEqual(run.reconciled_count, 3)
        self.assertEqual(run.suggested_count, 2)
        self.assertEqual(run.error_count, 0)
        self.assertTrue(run.message_ids.filtered(lambda m: "Auto-match: 3 of 5" in (m.body or "")))

    def test_payment_without_partner_is_not_matched_automatically(self):
        """F-23: a transaction and a pending payment both without partner share only the amount: no automatic match."""
        payment = self.env["account.payment"].create({
            "amount": 333.0, "payment_type": "inbound", "partner_type": "customer",
            "journal_id": self.bank.id, "date": D(2026, 3, 2)})
        payment.action_post()
        st = self._st_line(333.0, label="Transfer")
        self._run()
        self.assertFalse(st.is_reconciled)

    def test_idempotent(self):
        """AC-25.3: a second run reconciles nothing more and creates no duplicate."""
        inv = self._invoice(500.0)
        st = self._st_line(500.0, label=f"Pay {inv.name}")
        self._run()
        partials = self.env["account.partial.reconcile"].search_count([])
        self.assertTrue(st.is_reconciled)
        run2 = self._run()
        self.assertEqual(run2.reconciled_count, 0)
        self.assertEqual(self.env["account.partial.reconcile"].search_count([]), partials)

    def test_matching_rule_tolerance(self):
        """BR-AM-05: 1 % tolerance, difference written off with the rule's line."""
        self.env["account.reconcile.model"].create({
            "name": "Tolerance", "rule_type": "matching_rule", "payment_tolerance": 1.0,
            "payment_tolerance_type": "percentage",
            "line_ids": [Command.create({"account_id": self.expense.id, "amount_type": "percentage",
                                         "amount_string": "100", "label": "Short payment"})],
        })
        inv = self._invoice(1000.0)
        st = self._st_line(992.0, label=f"Pay {inv.name}")
        st_out = self._st_line(950.0, label=f"Pay {self._invoice(1000.0).name}")
        self._run()
        self.assertTrue(st.is_reconciled)
        self.assertIn(inv.payment_state, ("paid", "in_payment"))
        write_off = st.move_id.line_ids.filtered(lambda l: l.account_id == self.expense)
        self.assertAlmostEqual(write_off.balance, 8.0)
        self.assertFalse(st_out.is_reconciled, "5 % is outside the tolerance")

    def test_savepoint_isolates_errors(self):
        """BR-AM-01: one failing transaction is logged, the others are processed."""
        inv1 = self._invoice(100.0)
        inv2 = self._invoice(200.0)
        st1 = self._st_line(100.0, label=f"Pay {inv1.name}")
        st2 = self._st_line(200.0, label=f"Pay {inv2.name}")
        original = AutoMatcher.process

        def failing(matcher, st_line, run=None, deferred=None, post=None):
            if st_line == st1:
                st_line.payment_ref = "changed before failing"
                raise ValueError("Reconciliation model 'X' points to an archived account.")
            return original(matcher, st_line, run=run, deferred=deferred, post=post)

        with patch.object(AutoMatcher, "process", failing):
            run = self._run()
        self.assertEqual(run.error_count, 1)
        self.assertEqual(run.error_ids.st_line_id, st1)
        self.assertIn("archived account", run.error_ids.message)
        self.assertEqual(st1.payment_ref, f"Pay {inv1.name}", "rolled back to the savepoint")
        self.assertTrue(st2.is_reconciled)
        self.assertEqual(self.bank.ledgerline_automatch_error_count, 1)
        data = self.bank._get_journal_dashboard_data_batched()[self.bank.id]
        self.assertEqual(data["ledgerline_automatch_errors"], 1)

    def test_time_budget_resume(self):
        """Batch boundary + resume from the cursor when the time budget is over."""
        self.company.write({"ledgerline_automatch_batch_size": 2, "ledgerline_automatch_time_budget": -1})
        lines = self.env["account.bank.statement.line"]
        for i in range(5):
            inv = self._invoice(10.0 + i)
            lines |= self._st_line(10.0 + i, label=f"Pay {inv.name}")
        run = self.env["ledgerline.automatch.run"]._ledgerline_launch("manual", journals=self.bank)
        self.assertFalse(run._ledgerline_process(commit=no_commit))
        self.assertEqual(run.state, "running")
        self.assertEqual(run.processed_count, 2)
        self.assertEqual(run.last_st_line_id, lines.sorted("id")[1].id)
        self.company.ledgerline_automatch_time_budget = 600
        self.assertTrue(run._ledgerline_process(commit=no_commit))
        self.assertEqual(run.processed_count, 5)
        self.assertTrue(all(lines.mapped("is_reconciled")))

    def test_same_invoice_twice_in_a_batch(self):
        """Deferred batch reconciliation never uses one open item for two transactions."""
        inv = self._invoice(80.0)
        st1 = self._st_line(80.0, label=f"Pay {inv.name}")
        st2 = self._st_line(80.0, label=f"Again {inv.name}")
        run = self._run()
        self.assertTrue(st1.is_reconciled)
        self.assertFalse(st2.is_reconciled)
        self.assertEqual(run.reconciled_count, 1)
        self.assertIn(inv.payment_state, ("paid", "in_payment"))

    def test_import_scope_and_cron(self):
        """BR-IM-07 scope = new transactions; nightly cron creates one run per company."""
        inv = self._invoice(60.0)
        st_in = self._st_line(60.0, label=f"Pay {inv.name}")
        inv2 = self._invoice(70.0)
        st_out = self._st_line(70.0, label=f"Pay {inv2.name}")
        run = self.env["ledgerline.automatch.run"]._ledgerline_launch("import", journals=self.bank, st_lines=st_in)
        run._ledgerline_process(commit=no_commit)
        self.assertTrue(st_in.is_reconciled)
        self.assertFalse(st_out.is_reconciled)
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", lambda self, *a, **k: float("inf")):
            self.env["ledgerline.automatch.run"]._ledgerline_cron_automatch()
        cron_run = self.env["ledgerline.automatch.run"].search([("trigger", "=", "cron")], limit=1)
        self.assertEqual(cron_run.state, "done")
        self.assertTrue(st_out.is_reconciled)

    def test_suggestion_fingerprint(self):
        """BR-AM-07: the stored suggestion is dropped when the proposed item changes."""
        inv = self._invoice(500.0, partner=self.partner_a)
        st = self._st_line(400.0, label=f"Pay {inv.name}")
        detail = st.ledgerline_get_detail()
        self.assertEqual(detail["suggestion"]["confidence"], "medium")
        suggestion = st.ledgerline_suggestion_ids
        other = self._st_line(500.0)
        other.ledgerline_validate([{"type": "aml", "aml_id": self._term_line(inv).id}])
        detail = st.ledgerline_get_detail()
        self.assertFalse(suggestion.exists())
        self.assertFalse(detail["suggestion"] and detail["suggestion"]["items"])
