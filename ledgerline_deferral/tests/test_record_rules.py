# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import D, LedgerlineDeferralCommon


@tagged("post_install", "-at_install")
class TestDeferredReportRecordRules(LedgerlineDeferralCommon):
    """The deferral report reads the recognition entries and the deferral account with SQL: the read rules of the
    reader (Odoo 20 ``ir.access`` restrictions) must still apply there."""

    def setUp(self):
        super().setUp()
        self.report = self.env.ref("ledgerline_deferral.report_deferred_expense")
        self.options = {"period": {"preset": "custom", "date_from": "2024-01-01", "date_to": "2024-06-30"},
                        "comparison": {"mode": "none"}}

    def hide(self, domain):
        """A read restriction on the journal items for everyone but the superuser."""
        return self.env["ir.access"].create({
            "name": "test: hidden journal items", "model_id": self.env["ir.model"]._get_id("account.move.line"),
            "operation": "r", "domain": domain})

    def figures(self, payload):
        line = next(line for line in payload["lines"] if line["kind"] == "account")
        labels = [column["expression_label"] for column in payload["columns"]]
        return {key: line["v"][labels.index(key)] for key in ("total", "before", "current", "later")}

    def test_hidden_recognition_entries_are_not_counted(self):
        """1 200 over 2024, recognised monthly: March hidden from readers, so they see 500 recognised this period."""
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        self.hide("['|', ('date', '<', '2024-03-01'), ('date', '>', '2024-03-31')]")
        figures = self.figures(self.report.with_user(self.readonly).ledgerline_get_report(self.options))
        self.assertAlmostEqual(figures["total"], 1200.0, places=2)
        self.assertAlmostEqual(figures["current"], 500.0, places=2)
        self.assertAlmostEqual(figures["later"], 700.0, places=2)

    def test_the_control_balance_ignores_hidden_entries(self):
        """A correction of 50 on the deferral account that the reader may not see: no warning that discloses it."""
        self._bill(1200.0, D(2024, 1, 1), D(2024, 12, 31), D(2024, 1, 1))
        correction = self.env["account.move"].create({
            "move_type": "entry", "journal_id": self.journal_misc.id, "date": D(2024, 6, 30),
            "ledgerline_deferral_role": "recognition",
            "line_ids": [
                Command.create({"name": "Hidden correction", "account_id": self.account_prepaid.id, "credit": 50.0}),
                Command.create({"name": "Hidden correction", "account_id": self.company_data["default_account_assets"].id,
                                "debit": 50.0}),
            ],
        })
        correction.action_post()
        manager_warnings = self.report.with_user(self.manager).ledgerline_get_report(self.options)["warnings"]
        self.assertTrue([w for w in manager_warnings if w["type"] == "schedule_mismatch"])
        self.hide("[('name', '!=', 'Hidden correction')]")
        warnings = self.report.with_user(self.readonly).ledgerline_get_report(self.options)["warnings"]
        self.assertFalse([w for w in warnings if w["type"] == "schedule_mismatch"])
