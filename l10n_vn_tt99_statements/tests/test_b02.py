# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, VnCommon


@tagged("post_install", "-at_install")
class TestB02(VnCommon):
    """B02-DN: figures by indicator code, closing entries left out (BR-VN-06)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b02 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b02")


    def test_indirect_taxes_taken_out_of_revenue_are_not_deductions(self):
        """Appendix IV of TT99, B02-DN code 02: the indirect taxes (special consumption, export...) recorded as a debit
        of 511 against 333 lower the revenue but are not revenue deductions: code 01 is net of them, code 02 is not."""
        b02 = self.env.ref("l10n_vn_tt99_statements.vn_report_b02")
        before = self.payload(b02, self.year_options(2026))
        self.entry("2026-09-01", ("1311", 110, 0, self.partner_b), ("511", 0, 110))
        self.entry("2026-09-30", ("511", 10, 0), ("3332", 0, 10))
        payload = self.payload(b02, self.year_options(2026))
        self.assertEqual(self.value(payload, "B02_01"), self.value(before, "B02_01") + 100 * M)
        self.assertEqual(self.value(payload, "B02_02"), self.value(before, "B02_02"))
        self.assertEqual(self.value(payload, "B02_10"), self.value(before, "B02_10") + 100 * M)
    def test_current_year(self):
        payload = self.payload(self.b02, self.year_options(2026))
        expected = {
            "B02_01": 300 * M, "B02_02": 0, "B02_10": 300 * M, "B02_11": 180 * M, "B02_20": 120 * M,
            "B02_21": 0, "B02_22": 0, "B02_23": 5 * M, "B02_25": 0, "B02_26": 20 * M,
            "B02_30": 95 * M, "B02_31": 2 * M, "B02_32": 0, "B02_40": 2 * M,
            "B02_50": 97 * M, "B02_51": 0, "B02_52": 0, "B02_60": 97 * M,
        }
        for code, amount in expected.items():
            self.assertEqual(self.value(payload, code, "balance", "p0"), amount, code)

    def test_previous_year_column_ignores_closing_entries(self):
        """BR-VN-01: previous year next to the year; BR-VN-06: the closing entries of 2025 are not counted."""
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertEqual([g["key"] for g in payload["column_groups"]], ["p0", "p1"])
        self.assertEqual(payload["column_groups"][1]["date_from"], "2025-01-01")
        self.assertEqual(self.value(payload, "B02_01", "balance", "p1"), 150 * M)
        self.assertEqual(self.value(payload, "B02_11", "balance", "p1"), 100 * M)
        self.assertEqual(self.value(payload, "B02_50", "balance", "p1"), 50 * M)

    def test_net_profit_equals_change_in_retained_earnings(self):
        """AC-35.1: code 60 of B02 equals the change of B01 420b inside the year."""
        b01 = self.env.ref("l10n_vn_tt99_statements.vn_report_b01")
        current = self.payload(self.b02, self.year_options(2026))
        opening = self.payload(b01, self.as_of("2025-12-31"))
        closing = self.payload(b01, self.as_of("2026-12-31"))
        self.assertEqual(self.value(current, "B02_60", "balance", "p0"), 97 * M)
        self.assertEqual(self.value(closing, "B01_420b") - self.value(opening, "B01_420b"), 97 * M)

    def test_text_columns_once(self):
        payload = self.payload(self.b02, self.year_options(2026))
        labels = [(c["group_key"], c["expression_label"]) for c in payload["columns"]]
        self.assertEqual(labels, [("p0", "code"), ("p0", "note"), ("p0", "balance"), ("p1", "balance")])
        for line in payload["lines"]:
            self.assertEqual(len(line["v"]), 4)
        self.assertEqual(self.value(payload, "B02_50", "code"), "50")

    def test_closing_entry_is_the_only_thing_excluded(self):
        """Without the filter the 2025 revenue would be cancelled by the closing entry."""
        domain = self.env["ledgerline.handler.vn.b02"]._ledgerline_extra_domain(
            self.b02, self.b02._ledgerline_computation(self.year_options(2026))[0])
        self.assertTrue(domain)
        lines = self.env["account.move.line"].search([("company_id", "=", self.company.id)])
        excluded = lines.filtered_domain(~domain).move_id
        self.assertIn(self.closing_2025, excluded)
        self.assertEqual(len(excluded), 3)

    def test_borrowing_costs_use_the_company_tag(self):
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertEqual(self.value(payload, "B02_24"), 0)
        self.assertIn("borrowing_costs", [w["type"] for w in payload["warnings"]])
        tag = self.env["account.account.tag"].create({"name": "Borrowing costs", "applicability": "accounts"})
        self.account("6351").tag_ids = tag
        self.company.ledgerline_vn_borrowing_tag_id = tag
        self.entry("2026-09-01", ("6351", 3, 0), ("112", 0, 3))
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertEqual(self.value(payload, "B02_24"), 3 * M)
        self.assertEqual(self.value(payload, "B02_23"), 8 * M)  # 'of which' is part of financial expenses
        self.assertNotIn("borrowing_costs", [w["type"] for w in payload["warnings"]])

    def test_per_share_figures_are_manual(self):
        """Codes 70 and 71 are values typed in the report (external engine)."""
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertTrue(self.line(payload, "B02_70")["edit"])
        self.b02.ledgerline_set_external_value(
            self.year_options(2026), self.line(payload, "B02_70")["id"], "p0:balance", 1250)
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertEqual(self.value(payload, "B02_70", "balance", "p0"), 1250)

    def test_income_tax_posted_on_the_parent_account(self):
        """F-05: 821 is a postable account of the chart; tax posted on it is current income tax (51)."""
        self.entry("2026-12-31", ("821", 10, 0), ("3334", 0, 10))
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertEqual(self.value(payload, "B02_51", "balance", "p0"), 10 * M)
        self.assertEqual(self.value(payload, "B02_60", "balance", "p0"), 87 * M)

    def test_sales_returns_are_revenue_deductions(self):
        """F-09: a credit note debits 511: sales (01) stay gross and the return shows as a deduction (02)."""
        self.entry("2026-09-01", ("511", 10, 0), ("1311", 0, 10, self.partner_b))
        payload = self.payload(self.b02, self.year_options(2026))
        values = {code: self.value(payload, code, "balance", "p0") for code in ("B02_01", "B02_02", "B02_10")}
        self.assertEqual(values, {"B02_01": 300 * M, "B02_02": 10 * M, "B02_10": 290 * M})

    def test_result_account_outside_every_indicator_is_reported(self):
        """F-05: an account of classes 5 to 8 with movement in the period that no line reads would silently leave
        the profit wrong: it shows in a warning. 911 (closing) never does."""
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertNotIn("unmapped_accounts", {w["type"] for w in payload["warnings"]})
        self.entry("2026-09-01", ("627", 4, 0), ("112", 0, 4))
        payload = self.payload(self.b02, self.year_options(2026))
        warnings = {w["type"]: w["message"] for w in payload["warnings"]}
        self.assertIn("unmapped_accounts", warnings)
        self.assertIn("627", warnings["unmapped_accounts"])

    def _close_2026(self, transferred):
        """Closing entries of 2026 (BR-VN-06): the 2026 profit is 97 M; ``transferred`` is what goes to 4212."""
        e = self.entry
        e("2026-12-31", ("511", 300, 0), ("911", 0, 300))
        e("2026-12-31", ("911", 205, 0), ("632", 0, 180), ("642", 0, 20), ("635", 0, 5))
        e("2026-12-31", ("711", 2, 0), ("911", 0, 2))
        e("2026-12-31", ("911", transferred, 0), ("4212", 0, transferred))

    def test_closing_entries_that_transfer_the_profit_are_not_flagged(self):
        """The year is closed and 4212 received the profit of code 60: B02 and the books agree."""
        self._close_2026(97)
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertEqual(self.value(payload, "B02_60", "balance", "p0"), 97 * M)
        self.assertNotIn("closing_transfer", {w["type"] for w in payload["warnings"]})

    def test_closing_entries_that_transfer_another_amount_are_flagged(self):
        """The closing entries moved 90 M to 421 while B02 code 60 is 97 M: an account was not closed, or the
        closing is wrong. The statement still shows 97 M; the warning gives both figures."""
        self._close_2026(90)
        payload = self.payload(self.b02, self.year_options(2026))
        warnings = {w["type"]: w["message"] for w in payload["warnings"]}
        self.assertIn("closing_transfer", warnings)
        self.assertIn("90,000,000", warnings["closing_transfer"])
        self.assertIn("97,000,000", warnings["closing_transfer"])

    def test_closing_check_needs_the_whole_fiscal_year(self):
        """The closing entries carry the profit of the whole year: a report of one quarter cannot be compared."""
        self._close_2026(90)
        payload = self.payload(self.b02, {"period": {
            "preset": "custom", "date_from": "2026-10-01", "date_to": "2026-12-31"}})
        self.assertNotIn("closing_transfer", {w["type"] for w in payload["warnings"]})

    def test_distribution_does_not_disturb_the_closing_check(self):
        """A dividend debits 421 but does not touch 911: it is not a closing difference."""
        self._close_2026(97)
        self.entry("2026-12-31", ("4212", 10, 0), ("3388", 0, 10, self.partner_a))
        payload = self.payload(self.b02, self.year_options(2026))
        self.assertNotIn("closing_transfer", {w["type"] for w in payload["warnings"]})

    def test_the_closed_year_of_the_ledger_has_no_closing_difference(self):
        """2025 of the common ledger is closed correctly (profit 50 M moved to 4212)."""
        payload = self.payload(self.b02, self.year_options(2025))
        self.assertEqual(self.value(payload, "B02_60", "balance", "p0"), 50 * M)
        self.assertNotIn("closing_transfer", {w["type"] for w in payload["warnings"]})
