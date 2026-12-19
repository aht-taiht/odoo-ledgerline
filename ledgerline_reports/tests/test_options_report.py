# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LedgerlineCommon


@tagged("post_install", "-at_install")
class TestReportOptions(LedgerlineCommon):
    """BR-OP-01..06: defaults from the definition, invalid options ignored and reported."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gl = cls.env.ref("ledgerline_reports.report_general_ledger")
        cls.tb = cls.env.ref("ledgerline_reports.report_trial_balance")
        cls.company.ledgerline_cache_enabled = False

    def test_defaults(self):
        payload = self.gl.ledgerline_get_report({})
        self.assertEqual(payload["options"]["period"]["preset"], "this_year")
        self.assertEqual(payload["report"]["load_more_limit"], 80)
        self.assertEqual(payload["report"]["search_mode"], "server")
        self.assertEqual(payload["ignored_options"], [])

    def test_invalid_options_are_ignored(self):
        payload = self.gl.ledgerline_get_report({
            "period": {"preset": "custom", "date_from": "2026-12-31", "date_to": "2026-01-01"},
            "account_type": "receivable",
            "unreconciled_only": True,
            "journal_ids": ["x", -3, 999999],
        })
        self.assertEqual(set(payload["ignored_options"]), {"period", "account_type", "unreconciled"})
        self.assertEqual(payload["options"]["journal_ids"], [])
        self.assertFalse(payload["options"]["unreconciled_only"])

    def test_search_is_client_side_for_trial_balance(self):
        payload = self.tb.ledgerline_get_report(self.year_options(2025, search="abc"))
        self.assertEqual(payload["options"]["search"], "")
        self.assertEqual(payload["report"]["search_mode"], "client")

    def test_header_actions_hook(self):
        """`05` §3.1.10 / §17.5.5: no header action declared -> none shown, RPC refused."""
        payload = self.gl.ledgerline_get_report(self.year_options(2025))
        self.assertEqual(payload["report"]["header_actions"], [])
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            self.gl.ledgerline_header_action(self.year_options(2025), "generate")
