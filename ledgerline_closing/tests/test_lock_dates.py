# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import RedirectWarning, UserError
from odoo.tests import tagged

from .common import D, LedgerlineClosingCommon


@tagged("post_install", "-at_install")
class TestLockDates(LedgerlineClosingCommon):

    def test_lines_show_the_five_community_lock_dates(self):
        """F-LK-01 / BR-LK-01: five lines read from the Community fields of the company."""
        self.company.sudo().write({"sale_lock_date": D(2025, 9, 30)})
        self.env.cr.precommit.run()  # Community tracking is written at commit time
        wizard = self._wizard()
        self.assertEqual(
            wizard.line_ids.mapped("lock_field"),
            ["sale_lock_date", "purchase_lock_date", "tax_lock_date", "fiscalyear_lock_date", "hard_lock_date"],
        )
        sale = wizard.line_ids[0]
        self.assertEqual(sale.current_date, D(2025, 9, 30))
        self.assertIn("·", sale.last_changed, "last change read from the company chatter")
        self.assertEqual(wizard.line_ids[4].exception_label, "Not allowed")
        self.assertFalse(wizard.check_ids, "no new date, no check")
        self.assertFalse(wizard.can_save)

    def test_set_global_lock_saves_and_tracks(self):
        """AC-31.1: Global = 31/10 without unreconciled transactions → saved, tracked in the company chatter."""
        wizard = self._wizard(fiscalyear_lock_date=D(2025, 10, 31))
        self.assertTrue(wizard.can_save)
        self.assertFalse(wizard.blocking_summary)
        action = wizard.action_save()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(action["params"]["next"]["target"], "main")
        self.assertEqual(self.company.fiscalyear_lock_date, D(2025, 10, 31))
        self.env.cr.precommit.run()  # Community tracking is written at commit time
        new = self._wizard()
        self.assertEqual(new.line_ids[3].current_date, D(2025, 10, 31))
        self.assertTrue(new.line_ids[3].last_changed.startswith("Lan Tran"))

    def test_atomic_save_of_several_dates(self):
        """Q-UX-10: one save writes every changed date."""
        wizard = self._wizard(sale_lock_date=D(2025, 10, 31), purchase_lock_date=D(2025, 10, 31))
        wizard.action_save()
        self.assertEqual(self.company.sale_lock_date, D(2025, 10, 31))
        self.assertEqual(self.company.purchase_lock_date, D(2025, 10, 31))
        self.assertFalse(self.company.tax_lock_date)

    def test_unreconciled_transactions_block_global(self):
        """BR-LK-02/05: unreconciled bank transactions block Global; Save disabled with the reason."""
        st_line = self._statement_line(D(2025, 10, 15))
        self._statement_line(D(2025, 11, 15))  # after the lock date: ignored
        wizard = self._wizard(fiscalyear_lock_date=D(2025, 10, 31))
        check = self._checks(wizard)[("fiscalyear_lock_date", "unreconciled_bank")]
        self.assertEqual((check.severity, check.count), ("block", 1))
        self.assertFalse(wizard.can_save)
        self.assertIn("1 blocking check", wizard.blocking_summary)
        self.assertIn("Blocked: 1 unreconciled", wizard.line_ids[3].blocking_message)
        with self.assertRaises(UserError):
            wizard.action_save()
        self.assertFalse(self.company.fiscalyear_lock_date)
        action = check.action_open()
        self.assertEqual(self.env[action["res_model"]].search(action["domain"]), st_line)

    def test_check_counts_match_search(self):
        """AC-33.1: each count equals the search behind its 'Open list' button."""
        self._statement_line(D(2025, 10, 1))
        self._statement_line(D(2025, 10, 2))
        self.init_invoice("out_invoice", invoice_date="2025-10-10", amounts=[100])
        self.init_invoice("in_invoice", invoice_date="2025-10-11", amounts=[100])
        self._misc_entry(D(2025, 10, 12))
        wizard = self._wizard(
            sale_lock_date=D(2025, 10, 31), purchase_lock_date=D(2025, 10, 31),
            fiscalyear_lock_date=D(2025, 10, 31),
        )
        for check in wizard.check_ids.filtered("count"):
            action = check.action_open()
            self.assertEqual(self.env[action["res_model"]].search_count(action["domain"]), check.count, check.message)
        checks = self._checks(wizard)
        self.assertEqual(checks[("sale_lock_date", "draft")].count, 1)
        self.assertEqual(checks[("purchase_lock_date", "draft")].count, 1)
        self.assertEqual(checks[("fiscalyear_lock_date", "draft")].count, 3)
        self.assertEqual(checks[("fiscalyear_lock_date", "unreconciled_bank")].count, 2)

    def test_draft_entries_warn_soft_locks(self):
        """BR-LK-05: drafts in a soft-locked period are a warning; Save stays possible."""
        self.init_invoice("out_invoice", invoice_date="2025-10-10", amounts=[100], taxes=self.tax_sale_a)
        wizard = self._wizard(sale_lock_date=D(2025, 10, 31), tax_lock_date=D(2025, 10, 31))
        checks = self._checks(wizard)
        self.assertEqual(checks[("sale_lock_date", "draft")].severity, "warn")
        self.assertEqual(checks[("tax_lock_date", "draft")].count, 1)
        self.assertTrue(wizard.can_save)
        wizard.action_save()
        self.assertEqual(self.company.sale_lock_date, D(2025, 10, 31))

    def test_to_review_is_a_warning(self):
        """BR-LK-05: entries To Review on or before the Global date → warning only."""
        move = self._misc_entry(D(2025, 10, 5), post=True)
        move.sudo().review_state = "todo"
        wizard = self._wizard(fiscalyear_lock_date=D(2025, 10, 31))
        check = self._checks(wizard)[("fiscalyear_lock_date", "to_review")]
        self.assertEqual((check.severity, check.count), ("warn", 1))
        self.assertTrue(wizard.can_save)

    def test_hard_lock_blocked_by_draft(self):
        """AC-31.3: Hard = 31/10 with one draft entry of 15/10 → blocked; the list opens that entry."""
        draft = self._misc_entry(D(2025, 10, 15))
        wizard = self._wizard(hard_lock_date=D(2025, 10, 31))
        check = self._checks(wizard)[("hard_lock_date", "draft")]
        self.assertEqual((check.severity, check.count), ("block", 1))
        self.assertFalse(wizard.can_save)
        action = check.action_open()
        self.assertEqual(self.env["account.move"].search(action["domain"]), draft)

    def test_hard_lock_requires_typed_date(self):
        """BR-LK-03 / F-LK-05: the hard lock asks to type the date again before saving."""
        wizard = self._wizard(hard_lock_date=D(2025, 10, 31))
        action = wizard.action_save()
        self.assertEqual(action["res_model"], "ledgerline.lock.date.wizard")
        self.assertEqual(action["target"], "new")
        self.assertFalse(self.company.hard_lock_date, "nothing written before confirmation")
        self.assertTrue(wizard.has_hard_change)
        with self.assertRaises(UserError):
            wizard.action_confirm()
        wizard.hard_lock_confirmation = "10/30/2025"
        self.assertFalse(wizard.hard_lock_confirmed)
        with self.assertRaises(UserError):
            wizard.action_confirm()
        wizard.hard_lock_confirmation = " 10/31/2025 "
        self.assertTrue(wizard.hard_lock_confirmed)
        wizard.action_confirm()
        self.assertEqual(self.company.hard_lock_date, D(2025, 10, 31))

    def test_hard_lock_cannot_be_moved_back(self):
        """BR-LK-02/03: a hard lock can never move back — screen blocks it, Community refuses it too."""
        self.company.sudo().hard_lock_date = D(2025, 6, 30)
        wizard = self._wizard(hard_lock_date=D(2025, 5, 31))
        self.assertEqual(self._checks(wizard)[("hard_lock_date", "hard_back")].severity, "block")
        self.assertFalse(wizard.can_save)
        with self.assertRaises(UserError):
            wizard.action_save()
        wizard.hard_lock_confirmation = "2025-05-31"
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertEqual(self.company.hard_lock_date, D(2025, 6, 30))
        # The Community check stays the last line of defence (ADR-B3).
        with self.assertRaises(UserError):
            self.company.sudo().hard_lock_date = D(2025, 5, 31)

    def test_community_validation_still_runs(self):
        """BR-LK-02: if the ledger changes after the checks, Community `_validate_locks` still refuses."""
        wizard = self._wizard(fiscalyear_lock_date=D(2025, 10, 31))
        self.assertTrue(wizard.can_save)
        self._statement_line(D(2025, 10, 20))
        # action_save refreshes the checks first...
        with self.assertRaises(UserError):
            wizard.action_save()
        # ...and the write itself is the Community one.
        with self.assertRaises(RedirectWarning):
            wizard._ledgerline_apply()

    def test_checks_refresh_when_reading_again(self):
        """UX flow §3.3: fix the blocking item, come back → checks recomputed."""
        st_line = self._statement_line(D(2025, 10, 15))
        wizard = self._wizard(fiscalyear_lock_date=D(2025, 10, 31))
        self.assertFalse(wizard.can_save)
        st_line.unlink()
        # web_read refreshes stored rows, so it must not run on a read-only cursor.
        self.assertIs(type(wizard).web_read._readonly, False)
        data = wizard.web_read({"can_save": {}, "blocking_summary": {}})[0]
        self.assertTrue(data["can_save"])
        self.assertFalse(data["blocking_summary"])

    def test_move_back_offers_exception_by_default(self):
        """BR-LK-04: moving a soft lock back proposes a temporary exception (S-13 prefilled)."""
        self.company.sudo().sale_lock_date = D(2025, 9, 30)
        wizard = self._wizard(sale_lock_date=D(2025, 8, 31))
        action = wizard.action_save()
        self.assertEqual(action["target"], "new")
        self.assertIn("Sales", action["name"])
        self.assertEqual(wizard.move_back_choice, "exception")
        action = wizard.action_confirm()
        self.assertEqual(action["res_model"], "ledgerline.lock.exception.wizard")
        self.assertEqual(action["context"]["default_lock_date_field"], "sale_lock_date")
        self.assertEqual(action["context"]["default_lock_date"], "2025-08-31")
        self.assertEqual(self.company.sale_lock_date, D(2025, 9, 30), "nothing changed")

    def test_move_back_permanently_needs_reason(self):
        """BR-LK-04 / Q-BA-12: permanent move back requires a reason, written in the company chatter."""
        self.company.sudo().sale_lock_date = D(2025, 9, 30)
        wizard = self._wizard(sale_lock_date=D(2025, 8, 31))
        wizard.action_save()
        wizard.move_back_choice = "permanent"
        with self.assertRaises(UserError):
            wizard.action_confirm()
        wizard.move_back_reason = "Auditor adjustment AJE-07"
        wizard.action_confirm()
        self.assertEqual(self.company.sale_lock_date, D(2025, 8, 31))
        message = self.env["mail.message"].search(
            [("model", "=", "res.company"), ("res_id", "=", self.company.id), ("body", "ilike", "AJE-07")])
        self.assertEqual(len(message), 1)
        self.assertEqual(message.author_id, self.manager.partner_id)

    def test_check_performance_query_count(self):
        """NFR-P-18: the checks are a handful of COUNT queries, independent of data volume."""
        for day in range(1, 11):
            self._misc_entry(D(2025, 10, day))
        wizard = self._wizard(fiscalyear_lock_date=D(2025, 10, 31), hard_lock_date=D(2025, 9, 30))
        wizard.invalidate_model()
        with self.assertQueryCount(30):
            wizard._compute_check_ids()
