# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, VnCommon


@tagged("post_install", "-at_install")
class TestB01Tt99(VnCommon):
    """B01-DN lines checked against the instructions of Appendix IV of Circular 99/2025/TT-BTC
    (`products/account_ce_suite/f13_research_tt99.md`, section B)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b01 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b01")

    def b01_payload(self, options=None):
        return self.payload(self.b01, options or self.as_of("2026-12-31"))

    def values(self, payload, *codes):
        return {code: self.value(payload, code) for code in codes}

    def assert_moved(self, codes, post, expected):
        """Post ``post()`` and check that each code moved by ``expected[code]`` millions, the others not at all."""
        before = self.values(self.b01_payload(), *codes)
        post()
        payload = self.b01_payload()
        self.assertEqual(self.values(payload, *codes),
                         {code: before[code] + expected.get(code, 0) * M for code in codes})
        self.assertEqual(self.value(payload, "B01_280"), self.value(payload, "B01_440"))
        self.assertNotIn("unmapped_accounts", {w["type"] for w in payload["warnings"]})

    def test_other_investments_are_other_assets(self):
        """125 is 2281 (business cooperation contracts); 2288 (precious metals, art held for appreciation) is
        another asset: 165 when short term, 274 when long term."""
        def post():
            self.entry("2026-08-01", ("22811", 5, 0), ("112", 0, 5))
            self.entry("2026-08-01", ("22881", 6, 0), ("112", 0, 6))
            self.entry("2026-08-01", ("22882", 4, 0), ("112", 0, 4))
        self.assert_moved(("B01_125", "B01_165", "B01_274", "B01_263"), post,
                          {"B01_125": 5, "B01_165": 6, "B01_274": 4})

    def test_special_consumption_tax_of_imports_is_due_from_the_state(self):
        """1383 (new in TT99: special consumption tax paid on imports, to be deducted) is read with 333 on 163."""
        def post():
            self.entry("2026-08-02", ("13831", 3, 0), ("112", 0, 3))
            self.entry("2026-08-02", ("13832", 2, 0), ("112", 0, 2))
        self.assert_moved(("B01_163", "B01_135", "B01_215"), post, {"B01_163": 5})

    def test_shortage_awaiting_resolution_is_not_split_by_term(self):
        """137 is the whole debit of 1381."""
        def post():
            self.entry("2026-08-03", ("13811", 2, 0), ("112", 0, 2))
            self.entry("2026-08-03", ("13812", 3, 0), ("112", 0, 3))
        self.assert_moved(("B01_137", "B01_215"), post, {"B01_137": 5})

    def test_long_term_loans_are_held_to_maturity(self):
        """265 is 1281, 1282, 1283 and 1288 over twelve months: a long-term loan (12832) is not another receivable."""
        self.assert_moved(("B01_265", "B01_215"), lambda: self.entry("2026-08-04", ("12832", 8, 0), ("112", 0, 8)),
                          {"B01_265": 8})

    def test_inventory_provisions_follow_their_assets(self):
        """142 is the provision of the inventories of 141; the long-term work in progress (251) and the long-term
        spare parts (273) are shown net of their own provisions."""
        def post():
            self.entry("2026-09-01", ("1542", 9, 0), ("1532", 7, 0), ("112", 0, 16))
            self.entry("2026-09-02", ("632", 6, 0), ("22941", 0, 1), ("22942", 0, 2), ("22943", 0, 3))
        self.assert_moved(("B01_142", "B01_251", "B01_273"), post,
                          {"B01_142": -1, "B01_251": 9 - 2, "B01_273": 7 - 3})

    def test_interim_statement_splits_undistributed_profit_at_the_start_of_the_period(self):
        """For a quarter, 420a is the profit up to the start of the quarter and 420b the profit of the quarter.

        Ledger: 4212 holds 50 M from 2025; 2026 results: +120 M in February (300 - 180), -25 M in April and May
        (642 20, 635 5), +2 M in July."""
        payload = self.b01_payload(self.as_of("2026-06-30", extra={"statement": "quarter"}))
        self.assertEqual(self.values(payload, "B01_420a", "B01_420b"),
                         {"B01_420a": 120 * M, "B01_420b": (50 - 25) * M})
        self.assertEqual(self.value(payload, "B01_420"), 145 * M)
        # the opening column is the statement of the previous year end: 4212 of 2025 is not moved to 420a
        self.assertEqual(self.value(payload, "B01_420b", "opening"), 50 * M)

    def test_half_year_statement_splits_at_the_start_of_the_half(self):
        payload = self.b01_payload(self.as_of("2026-09-30", extra={"statement": "half"}))
        self.assertEqual(self.values(payload, "B01_420a", "B01_420b"),
                         {"B01_420a": (120 - 25) * M, "B01_420b": (50 + 2) * M})

    def test_annual_statement_by_default_and_for_unknown_values(self):
        for extra in ({}, {"statement": "weekly"}):
            payload = self.b01_payload(self.as_of("2026-06-30", extra=extra))
            self.assertEqual(self.value(payload, "B01_420a"), 0, extra)

    def test_annual_statement_keeps_the_whole_year_in_420b(self):
        payload = self.b01_payload(self.year_options(2026))
        self.assertEqual(self.values(payload, "B01_420a", "B01_420b"),
                         {"B01_420a": 0, "B01_420b": (50 + 120 - 25 + 2) * M})

    def test_previous_year_profit_warning_names_the_tt99_codes(self):
        """The undistributed profit lines of TT99 are 420a / 420b (421 is the account, not the line)."""
        message = next(w["message"] for w in self.b01_payload()["warnings"] if w["type"] == "retained_not_transferred")
        self.assertIn("420a", message)
        self.assertNotIn("421a", message)

    # -- option O2: restricted cash (Appendix IV: 111 is cash "không bị hạn chế"; 165 / 274 hold the restricted part)
    def restricted_deposit(self, term=None):
        account = self.env["account.account"].create({
            "code": "1129", "name": "Escrow deposit", "account_type": "asset_cash", "company_ids": [self.company.id]})
        if term:
            tag = self.env["account.account.tag"].create({"name": f"Restricted cash ({term})", "applicability": "accounts"})
            account.tag_ids = tag
            self.company[f"ledgerline_vn_restricted_cash_{term}_tag_id"] = tag
        self.entry("2026-08-05", ("1129", 6, 0), ("112", 0, 6))
        return account

    def test_cash_is_cash_until_the_company_marks_it_restricted(self):
        self.assert_moved(("B01_111", "B01_165", "B01_274"), self.restricted_deposit, {})

    def test_short_term_restricted_cash_is_an_other_short_term_asset(self):
        self.assert_moved(("B01_111", "B01_165", "B01_274"), lambda: self.restricted_deposit("short"),
                          {"B01_111": -6, "B01_165": 6})

    def test_long_term_restricted_cash_is_an_other_long_term_asset(self):
        self.assert_moved(("B01_111", "B01_165", "B01_274"), lambda: self.restricted_deposit("long"),
                          {"B01_111": -6, "B01_274": 6})
