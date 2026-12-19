# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferredReport(LedgerlineDeferralCommon):

    def setUp(self):
        super().setUp()
        self.report = self.env.ref("ledgerline_deferral.report_deferred_expense")
        self.options = {
            "period": {
                "preset": "custom",
                "date_from": "2024-01-01",
                "date_to": "2024-06-30",
            },
            "comparison": {"mode": "none"},
        }

    def _payload(self, options=None, user=None, search=None):
        opts = dict(self.options)
        if search:
            opts["search"] = search
        report = self.report.with_user(user or self.manager)
        return report.ledgerline_get_report(opts)

    def _account_line(self, payload):
        lines = [line for line in payload["lines"] if line["kind"] == "account"]
        self.assertEqual(len(lines), 1)
        return lines[0]

    def _column(self, payload, label):
        return next(index for index, column in enumerate(payload["columns"])
                    if column["expression_label"] == label)

    def _manual_mode(self):
        self.company.ledgerline_deferral_expense_mode = "manual"

    def test_amounts_by_period_and_document(self):
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self._manual_mode()
        self._bill(2400.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload()
        line = self._account_line(payload)
        for actual, expected in zip(line["v"][4:], [3600.0, 0.0, 1800.0, 1800.0], strict=True):
            self.assertAlmostEqual(actual, expected, places=2)
        page = self.report.with_user(self.manager).ledgerline_get_page(
            self.options, line["id"], None, "first", 80)
        self.assertEqual(len(page["rows"]), 2)
        values = sorted(row["v"][4:] for row in page["rows"])
        for actual, expected in zip(values[0] + values[1],
                                    [1200.0, 0.0, 600.0, 600.0, 2400.0, 0.0, 1200.0, 1200.0],
                                    strict=True):
            self.assertAlmostEqual(actual, expected, places=2)

    def test_detail_page_first_and_last_respect_the_limit(self):
        """D-06: a page never returns more than the requested limit."""
        self._manual_mode()
        for index in range(25):
            self._bill(120.0 + index, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload()
        line = self._account_line(payload)
        report = self.report.with_user(self.manager)
        first = report.ledgerline_get_page(self.options, line["id"], None, "first", 20)
        self.assertEqual(len(first["rows"]), 20)
        self.assertTrue(first["has_next"])
        last = report.ledgerline_get_page(self.options, line["id"], None, "last", 20)
        self.assertEqual(len(last["rows"]), 20)
        self.assertTrue(last["has_prev"])
        self.assertNotEqual(first["rows"][0]["id"], last["rows"][0]["id"])
        following = report.ledgerline_get_page(
            self.options, line["id"], first["cursor_next"], "next", 20)
        self.assertEqual(len(following["rows"]), 5)
        self.assertFalse(following["has_next"])

    def test_total_equals_before_plus_current_plus_later(self):
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload()
        for line in payload["lines"]:
            if line["kind"] == "total":
                continue
            total, before, current, later = line["v"][4:]
            self.assertAlmostEqual(total, before + current + later, places=2)

    def test_later_equals_prepaid_balance_at_report_date(self):
        """BR-DF-07: for generated documents Later = prepaid account balance at the report date."""
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload()
        later = self._account_line(payload)["v"][self._column(payload, "later")]
        self.assertAlmostEqual(later, 600.0, places=2)
        prepaid = self.env["account.move.line"].search([
            ("account_id", "=", self.account_prepaid.id),
            ("parent_state", "=", "posted"),
            ("date", "<=", D(2024, 6, 30)),
            ("move_id.ledgerline_deferral_role", "in", ("origin", "recognition")),
        ])
        self.assertAlmostEqual(sum(prepaid.mapped("balance")), later, places=2)
        self.assertFalse([w for w in payload["warnings"] if w["type"] == "schedule_mismatch"])

    def test_manually_edited_entry_warns_schedule_mismatch(self):
        """BR-DF-07 / §17.5.4: a manual correction entry triggers the yellow control banner."""
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload()
        self.assertFalse([w for w in payload["warnings"] if w["type"] == "schedule_mismatch"])
        # A correction entry on the prepaid account, tagged as a deferral entry but not read by
        # the schedule: Later (from the entries) and the prepaid balance no longer agree.
        correction = self.env["account.move"].create({
            "move_type": "entry",
            "journal_id": self.journal_misc.id,
            "date": D(2024, 6, 30),
            "ledgerline_deferral_role": "recognition",
            "line_ids": [
                Command.create({
                    "name": "Manual correction",
                    "account_id": self.account_prepaid.id,
                    "credit": 50.0,
                    "ledgerline_deferral_source_line_id": bill.invoice_line_ids.id,
                }),
                Command.create({
                    "name": "Manual correction",
                    "account_id": self.company_data["default_account_assets"].id,
                    "debit": 50.0,
                }),
            ],
        })
        correction.action_post()
        payload = self._payload()
        warning = next(w for w in payload["warnings"] if w["type"] == "schedule_mismatch")
        self.assertIn("differ from the schedule", warning["message"])
        self.assertIn("50", warning["message"])
        self.assertAlmostEqual(self._account_line(payload)["v"][self._column(payload, "later")], 600.0, places=2)

    def test_manual_entry_warning_and_batch(self):
        self._manual_mode()
        self._bill(2400.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload()
        self.assertTrue(any(w["type"] == "manual_missing" for w in payload["warnings"]))
        self._wizard(date=D(2024, 6, 30)).action_generate()
        payload = self._payload()
        self.assertFalse(any(w["type"] in ("manual_missing", "manual_stale")
                            for w in payload["warnings"]))

    def test_header_action_only_for_manager_in_manual_mode(self):
        self._manual_mode()
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        manager_payload = self._payload(user=self.manager)
        self.assertTrue(any(action["key"] == "generate"
                            for action in manager_payload["report"]["header_actions"]))
        self.assertFalse(self._payload(user=self.readonly)["report"]["header_actions"])
        action = self.report.with_user(self.manager).ledgerline_header_action(
            self.options, "generate")
        self.assertEqual(action["res_model"], "ledgerline.deferral.generate.wizard")
        self.assertEqual(action["context"]["default_kind"], "expense")

    def test_automatic_mode_has_no_header_action(self):
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload()
        self.assertFalse(payload["report"]["header_actions"])

    def test_server_search_on_documents(self):
        bill = self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self._manual_mode()
        self._bill(2400.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload(search=bill.name)
        self.assertEqual(payload["search"]["matched_lines"], 1)
        line = self._account_line(payload)
        for actual, expected in zip(line["v"][4:], [1200.0, 0.0, 600.0, 600.0], strict=True):
            self.assertAlmostEqual(actual, expected, places=2)

    def test_revenue_report_shows_positive_amounts(self):
        self._invoice(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        report = self.env.ref("ledgerline_deferral.report_deferred_revenue")
        payload = report.with_user(self.manager).ledgerline_get_report(self.options)
        lines = [line for line in payload["lines"] if line["kind"] == "account"]
        for actual, expected in zip(lines[0]["v"][4:], [1200.0, 0.0, 600.0, 600.0], strict=True):
            self.assertAlmostEqual(actual, expected, places=2)

    def test_readonly_can_open_report(self):
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        payload = self._payload(user=self.readonly)
        self.assertTrue(payload["lines"])
