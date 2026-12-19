# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, VnCommon


@tagged("post_install", "-at_install")
class TestTrialBalanceVn(VnCommon):
    """Bảng cân đối tài khoản: dual-side accounts by partner (BR-VN-07)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.report = cls.env.ref("l10n_vn_tt99_statements.vn_report_trial_balance")

    def account_line(self, payload, code):
        account = self.account(code)
        return next(line for line in payload["lines"] if line["id"] == f"H:tb/account_id:{account.id}")

    def columns(self, payload):
        return {c["key"].split(":")[1] + (":" + c["key"].split(":")[0] if c["key"].startswith("p") else ""): i
                for i, c in enumerate(payload["columns"])}

    def test_dual_side_account_shows_both_sides(self):
        payload = self.payload(self.report, self.year_options(2026))
        line = self.account_line(payload, "1311")
        cols = {c["key"]: i for i, c in enumerate(payload["columns"])}
        self.assertEqual(line["v"][cols["ending:ending_debit"]], 400 * M)
        self.assertEqual(line["v"][cols["ending:ending_credit"]], 40 * M)
        self.assertEqual(line["v"][cols["opening:opening_debit"]], 150 * M)
        self.assertEqual(line["v"][cols["opening:opening_credit"]], 0)
        # movements are not split
        self.assertEqual(line["v"][cols["p0:debit"]], 330 * M)
        self.assertEqual(line["v"][cols["p0:credit"]], 120 * M)

    def test_net_option_gives_one_side(self):
        payload = self.payload(self.report, self.year_options(2026, extra={"dual_side": "net"}))
        line = self.account_line(payload, "1311")
        cols = {c["key"]: i for i, c in enumerate(payload["columns"])}
        self.assertEqual(line["v"][cols["ending:ending_debit"]], 360 * M)
        self.assertEqual(line["v"][cols["ending:ending_credit"]], 0)

    def test_account_outside_the_list_stays_net(self):
        payload = self.payload(self.report, self.year_options(2026))
        line = self.account_line(payload, "112")
        cols = {c["key"]: i for i, c in enumerate(payload["columns"])}
        self.assertEqual(line["v"][cols["ending:ending_debit"]], 955 * M)
        self.assertEqual(line["v"][cols["ending:ending_credit"]], 0)

    def test_totals_debit_equals_credit(self):
        """The total line of every side balances, split or not."""
        for extra in ({"dual_side": "split"}, {"dual_side": "net"}):
            payload = self.payload(self.report, self.year_options(2026, extra=extra))
            total = next(line for line in payload["lines"] if line["id"] == "H:tb/total")
            cols = {c["key"]: i for i, c in enumerate(payload["columns"])}
            for debit, credit in (("opening:opening_debit", "opening:opening_credit"), ("p0:debit", "p0:credit"),
                                  ("ending:ending_debit", "ending:ending_credit")):
                self.assertAlmostEqual(total["v"][cols[debit]], total["v"][cols[credit]], places=2, msg=extra)

    def test_dual_side_prefixes_come_from_settings(self):
        self.company.ledgerline_vn_dual_side_prefixes = "331"
        payload = self.payload(self.report, self.year_options(2026))
        cols = {c["key"]: i for i, c in enumerate(payload["columns"])}
        self.assertEqual(self.account_line(payload, "1311")["v"][cols["ending:ending_credit"]], 0)
        line = self.account_line(payload, "3311")
        self.assertEqual(line["v"][cols["ending:ending_credit"]], 270 * M)
        self.assertEqual(line["v"][cols["ending:ending_debit"]], 30 * M)

    def test_account_tree_on_three_characters(self):
        payload = self.payload(self.report, self.year_options(2026))
        ids = {line["id"] for line in payload["lines"]}
        self.assertIn("H:tb/prefix:131", ids)
        self.assertIn("H:tb/prefix:1", ids)

    def test_invalid_dual_side_prefixes(self):
        with self.assertRaises(Exception):
            self.company.ledgerline_vn_dual_side_prefixes = "131, abc"
