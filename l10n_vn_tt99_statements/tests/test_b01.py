# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, VnCommon


@tagged("post_install", "-at_install")
class TestB01(VnCommon):
    """B01-DN: figures by indicator code (`03` 6.4.2), BR-VN-01..05."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b01 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b01")

    def b01_payload(self, day="2026-12-31"):
        return self.payload(self.b01, self.as_of(day))

    def test_totals_balance(self):
        """Assets (280) equal resources (440), at the date and at the start of the year."""
        payload = self.b01_payload()
        self.assertEqual(self.value(payload, "B01_280"), 1487 * M)
        self.assertEqual(self.value(payload, "B01_440"), 1487 * M)
        self.assertEqual(self.value(payload, "B01_280", "opening"), 1200 * M)
        self.assertEqual(self.value(payload, "B01_440", "opening"), 1200 * M)
        self.assertFalse([w for w in payload["warnings"] if w["type"] in ("unbalanced", "unmapped_accounts")])

    def test_columns(self):
        """Code, note, closing balance, opening balance (BR-VN-01); the code is text from the data."""
        payload = self.b01_payload()
        self.assertEqual([c["expression_label"] for c in payload["columns"]], ["code", "note", "balance", "opening"])
        self.assertEqual(self.value(payload, "B01_111", "code"), "111")
        self.assertEqual(payload["columns"][self.col(payload, "code")]["figure_type"], "string")

    def test_assets(self):
        payload = self.b01_payload()
        expected = {
            "B01_111": 957 * M, "B01_112": 0, "B01_110": 957 * M,
            "B01_131": 400 * M,  # customer C's credit balance is not netted against customer B (BR-VN-03)
            "B01_132": 30 * M,   # supplier D has a debit balance on 3311
            "B01_130": 430 * M, "B01_141": 40 * M, "B01_140": 40 * M, "B01_100": 1427 * M,
            "B01_222": 60 * M, "B01_221": 60 * M, "B01_220": 60 * M, "B01_200": 60 * M,
        }
        for code, amount in expected.items():
            self.assertEqual(self.value(payload, code), amount, code)

    def test_dual_side_receivable_and_payable(self):
        """BR-VN-03: partners with a debit balance go to assets, partners with a credit balance to liabilities."""
        payload = self.b01_payload()
        self.assertEqual(self.value(payload, "B01_312"), 40 * M)   # customer C paid in advance
        self.assertEqual(self.value(payload, "B01_311"), 270 * M)  # supplier A
        self.assertEqual(self.value(payload, "B01_132"), 30 * M)   # supplier D
        opening = self.b01_payload("2026-12-31")
        self.assertEqual(self.value(opening, "B01_131", "opening"), 150 * M)
        self.assertEqual(self.value(opening, "B01_311", "opening"), 150 * M)
        self.assertEqual(self.value(opening, "B01_312", "opening"), 0)

    def test_liabilities_and_equity(self):
        payload = self.b01_payload()
        expected = {
            "B01_314": 30 * M, "B01_310": 340 * M, "B01_300": 340 * M,
            "B01_411a": 1000 * M, "B01_411": 1000 * M,
            "B01_400": 1147 * M, "B01_440": 1487 * M,
        }
        for code, amount in expected.items():
            self.assertEqual(self.value(payload, code), amount, code)

    def test_undistributed_profit_includes_unclosed_result(self):
        """A-VN-3: the 2026 result is not closed yet but the balance sheet still balances."""
        payload = self.b01_payload()
        self.assertEqual(self.value(payload, "B01_420a"), 0)
        self.assertEqual(self.value(payload, "B01_420b"), 147 * M)  # 50 M on 4212 + 97 M of 2026
        self.assertEqual(self.value(payload, "B01_420"), 147 * M)
        # at the start of the year only the closed 2025 result (50 M) is there
        self.assertEqual(self.value(payload, "B01_420", "opening"), 50 * M)

    def test_closing_the_year_does_not_change_the_statement(self):
        before = self.value(self.b01_payload(), "B01_420")
        self.entry("2026-12-31", ("511", 300, 0), ("911", 0, 300))
        self.entry("2026-12-31", ("911", 205, 0), ("632", 0, 180), ("642", 0, 20), ("635", 0, 5))
        self.entry("2026-12-31", ("711", 2, 0), ("911", 0, 2))
        self.entry("2026-12-31", ("911", 97, 0), ("4212", 0, 97))
        payload = self.b01_payload()
        self.assertEqual(self.value(payload, "B01_420"), before)
        self.assertEqual(self.value(payload, "B01_440"), self.value(payload, "B01_280"))

    def test_unmapped_account_is_reported(self):
        """BR-VN-05: an account outside every indicator shows up in a warning and unbalances the statement."""
        self.env["account.account"].create({
            "code": "199", "name": "Not in the chart", "account_type": "asset_current",
            "company_ids": [(6, 0, self.company.ids)]})
        self.entry("2026-08-01", ("199", 5, 0), ("112", 0, 5))
        payload = self.b01_payload()
        types = {w["type"]: w for w in payload["warnings"]}
        self.assertIn("unmapped_accounts", types)
        self.assertIn("199", types["unmapped_accounts"]["message"])
        self.assertIn("unbalanced", types)

    def test_unavailable_for_other_chart(self):
        """The report is only offered to companies using the Vietnam chart of accounts."""
        other = self.setup_other_company(name="No VN chart")["company"]
        other.chart_template = False
        self.assertTrue(self.b01._ledgerline_is_available(self.company))
        self.assertFalse(self.b01._ledgerline_is_available(other))

    def test_comparison_is_not_offered(self):
        payload = self.payload(self.b01, self.as_of("2026-12-31", comparison={"mode": "previous", "count": 1}))
        self.assertIn("comparison", payload["ignored_options"])
        self.assertEqual(len(payload["column_groups"]), 1)

    def test_cash_in_transit_is_cash(self):
        """F-04: a payment registered but not yet on a bank statement sits in 113/1131/1132: it is cash (111)."""
        before = self.value(self.b01_payload(), "B01_111")
        self.entry("2026-08-01", ("1131", 50, 0), ("1311", 0, 50, self.partner_b))
        payload = self.b01_payload()
        self.assertEqual(self.value(payload, "B01_111"), before + 50 * M)
        self.assertEqual(self.value(payload, "B01_280"), self.value(payload, "B01_440"))
        self.assertNotIn("unmapped_accounts", {w["type"] for w in payload["warnings"]})

    def test_long_term_tools_and_work_in_progress(self):
        """F-08: long-term tools (1532) and long-term work in progress (1542) are non-current assets."""
        self.entry("2026-09-01", ("1532", 7, 0), ("112", 0, 7))
        self.entry("2026-09-01", ("1542", 9, 0), ("112", 0, 9))
        payload = self.b01_payload()
        values = {code: self.value(payload, code) for code in ("B01_141", "B01_251", "B01_273")}
        self.assertEqual(values, {"B01_141": 40 * M, "B01_251": 9 * M, "B01_273": 7 * M})
        self.assertEqual(self.value(payload, "B01_280"), self.value(payload, "B01_440"))

    def test_entries_on_parent_accounts(self):
        """F-07: the parent accounts of the chart can be posted to; each is read on the line of its main child."""
        codes = ("B01_131", "B01_411a", "B01_161", "B01_320", "B01_420a")
        before = {code: self.value(self.b01_payload(), code) for code in codes}
        self.entry("2026-10-01", ("131", 11, 0, self.partner_b), ("4111", 0, 11))
        self.entry("2026-10-02", ("242", 3, 0), ("3388", 0, 3, self.partner_a))
        self.entry("2026-10-03", ("112", 4, 0), ("421", 0, 4))
        payload = self.b01_payload()
        self.assertEqual({code: self.value(payload, code) for code in codes}, {
            "B01_131": before["B01_131"] + 11 * M, "B01_411a": before["B01_411a"] + 11 * M,
            "B01_161": before["B01_161"] + 3 * M, "B01_320": before["B01_320"] + 3 * M,
            "B01_420a": before["B01_420a"] + 4 * M})
        self.assertNotIn("unmapped_accounts", {w["type"] for w in payload["warnings"]})
        self.assertEqual(self.value(payload, "B01_280"), self.value(payload, "B01_440"))

    def test_every_balance_sheet_account_of_the_chart_is_read(self):
        """F-07: no account of classes 1 to 4 of the l10n_vn chart is left out of the statement."""
        # accounts of the chart template only: other modules may add their own (e.g. foreign tax accounts)
        chart_ids = self.env["ir.model.data"].search([
            ("model", "=", "account.account"), ("module", "=", "account"),
            ("name", "=like", f"{self.company.id}_chart%")]).mapped("res_id")
        accounts = self.env["account.account"].browse(chart_ids).with_company(self.company).filtered(
            lambda a: a.code[:1] in "1234" and a.code != "41111")
        self.assertGreater(len(accounts), 150)
        lines = [(0, 0, {"account_id": a.id, "debit": 1000.0, "name": a.code}) for a in accounts]
        lines.append((0, 0, {"account_id": self.account("41111").id, "credit": 1000.0 * len(accounts), "name": "41111"}))
        move = self.env["account.move"].with_company(self.company).create({
            "move_type": "entry", "journal_id": self.journal.id, "date": "2026-11-30", "line_ids": lines})
        move.action_post()
        warnings = {w["type"]: w["message"] for w in self.b01_payload()["warnings"]}
        self.assertNotIn("unmapped_accounts", warnings, warnings.get("unmapped_accounts"))

    def test_previous_year_profit_left_in_4212_is_flagged(self):
        """F-11: the 2025 profit closed to 4212 and not moved to 4211 is shown with the current year (420b)."""
        payload = self.b01_payload()
        self.assertIn("retained_not_transferred", {w["type"] for w in payload["warnings"]})
        self.entry("2026-01-01", ("4212", 50, 0), ("4211", 0, 50))
        payload = self.b01_payload()
        self.assertNotIn("retained_not_transferred", {w["type"] for w in payload["warnings"]})
