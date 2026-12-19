# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import M, VnCommon


@tagged("post_install", "-at_install")
class TestB03(VnCommon):
    """B03-DN direct and indirect (BR-VN-08, BR-VN-05)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.direct = cls.env.ref("l10n_vn_tt99_statements.vn_report_b03d")
        cls.indirect = cls.env.ref("l10n_vn_tt99_statements.vn_report_b03i")

    def test_direct_method(self):
        payload = self.payload(self.direct, self.year_options(2026))
        expected = {
            "B03D_01": 120 * M, "B03D_02": -30 * M, "B03D_03": -20 * M, "B03D_04": -5 * M, "B03D_05": 0,
            "B03D_06": 2 * M, "B03D_07": 0, "B03D_20": 67 * M,
            "B03D_21": -60 * M, "B03D_30": -60 * M, "B03D_40": 0,
            "B03D_50": 7 * M, "B03D_60": 950 * M, "B03D_61": 0, "B03D_70": 957 * M,
        }
        for code, amount in expected.items():
            self.assertEqual(self.value(payload, code, "balance", "p0"), amount, code)
        self.assertFalse([w for w in payload["warnings"] if w["type"] in ("cash_control", "unclassified_cash")])

    def test_previous_year_and_opening_cash(self):
        payload = self.payload(self.direct, self.year_options(2026))
        self.assertEqual(self.value(payload, "B03D_31", "balance", "p1"), 1000 * M)
        self.assertEqual(self.value(payload, "B03D_02", "balance", "p1"), -50 * M)
        self.assertEqual(self.value(payload, "B03D_60", "balance", "p1"), 0)
        self.assertEqual(self.value(payload, "B03D_70", "balance", "p1"), 950 * M)
        # closing cash of the period = opening cash of the next one
        self.assertEqual(self.value(payload, "B03D_60", "balance", "p0"), self.value(payload, "B03D_70", "balance", "p1"))

    def test_closing_cash_is_b01_cash(self):
        b01 = self.payload(self.env.ref("l10n_vn_tt99_statements.vn_report_b01"), self.as_of("2026-12-31"))
        b03 = self.payload(self.direct, self.year_options(2026))
        self.assertEqual(self.value(b03, "B03D_70", "balance", "p0"), self.value(b01, "B01_110"))

    def test_transfer_between_cash_accounts_drops_out(self):
        self.entry("2026-08-01", ("111", 10, 0), ("112", 0, 10))
        payload = self.payload(self.direct, self.year_options(2026))
        self.assertEqual(self.value(payload, "B03D_50", "balance", "p0"), 7 * M)
        self.assertFalse([w for w in payload["warnings"] if w["type"] == "unclassified_cash"])

    def test_unclassified_cash_movement_is_flagged(self):
        """A counterpart account without a mapping rule goes to the control line."""
        self.entry("2026-08-01", ("112", 1, 0), ("352", 0, 1))
        payload = self.payload(self.direct, self.year_options(2026))
        warning = next(w for w in payload["warnings"] if w["type"] == "unclassified_cash")
        self.assertIn("1,000,000", warning["message"])
        self.assertTrue([w for w in payload["warnings"] if w["type"] == "cash_control"])
        self.assertEqual(self.value(payload, "B03D_50", "balance", "p0"), 7 * M)

    def test_mapping_rule_changes_classification(self):
        """A company rule comes before the shared default and a journal can tell movements apart."""
        Map = self.env["ledgerline.vn.cashflow.map"]
        before = self.value(self.payload(self.direct, self.year_options(2026)), "B03D_21", "balance", "p0")
        self.assertEqual(before, -60 * M)
        Map.create({"company_id": self.company.id, "account_prefix": "211", "direction": "out", "line_code": "07"})
        payload = self.payload(self.direct, self.year_options(2026))
        self.assertEqual(self.value(payload, "B03D_21", "balance", "p0"), 0)
        self.assertEqual(self.value(payload, "B03D_07", "balance", "p0"), -60 * M)
        self.assertEqual(self.value(payload, "B03D_20", "balance", "p0"), 7 * M)

    def test_mapping_rule_on_journal(self):
        Map = self.env["ledgerline.vn.cashflow.map"]
        journal = self.env["account.journal"].create({
            "name": "Fixed assets", "code": "FXA", "type": "general", "company_id": self.company.id})
        Map.create({"company_id": self.company.id, "account_prefix": "331", "direction": "out",
                    "line_code": "21", "journal_id": journal.id})
        self.entry("2026-09-01", ("3311", 25, 0, self.partner_a), ("112", 0, 25), journal=journal)
        payload = self.payload(self.direct, self.year_options(2026))
        self.assertEqual(self.value(payload, "B03D_21", "balance", "p0"), -85 * M)
        self.assertEqual(self.value(payload, "B03D_02", "balance", "p0"), -30 * M)

    def test_mapping_constraints(self):
        Map = self.env["ledgerline.vn.cashflow.map"]
        with self.assertRaises(Exception):
            Map.create({"account_prefix": "51x", "line_code": "01", "direction": "in"})
        with self.assertRaises(Exception):
            Map.create({"account_prefix": "511", "line_code": "99", "direction": "in"})
        with self.assertRaises(Exception):
            Map.create({"account_prefix": "511", "exclude_prefixes": "a", "line_code": "01", "direction": "in"})

    def test_default_mapping_data(self):
        rules = self.env["ledgerline.vn.cashflow.map"].search([("company_id", "=", False)])
        self.assertGreater(len(rules), 80)
        codes = set(rules.mapped("line_code"))
        for code in ("01", "02", "03", "04", "05", "06", "07", "21", "22", "23", "24", "25", "26", "27",
                     "31", "32", "33", "34", "35", "36", "61"):
            self.assertIn(code, codes)

    def test_payments_out_of_provisions_and_price_fund_are_other_operating_payments(self):
        """Appendix IV of TT99, B03-DN code 07: payments made directly out of provisions (352) and out of the
        other funds, the price stabilisation fund (357) included."""
        self.entry("2026-08-01", ("3521", 4, 0), ("112", 0, 4))
        self.entry("2026-08-02", ("357", 3, 0), ("112", 0, 3))
        payload = self.payload(self.direct, self.year_options(2026))
        self.assertEqual(self.value(payload, "B03D_07", "balance", "p0"), -7 * M)
        self.assertFalse([w for w in payload["warnings"] if w["type"] == "unclassified_cash"])

    def test_indirect_method(self):
        payload = self.payload(self.indirect, self.year_options(2026))
        self.assertEqual(self.value(payload, "B03I_01", "balance", "p0"), 97 * M)   # profit before tax = B02 code 50
        self.assertEqual(self.value(payload, "B03I_08", "balance", "p0"), 97 * M)
        self.assertEqual(self.value(payload, "B03I_09", "balance", "p0"), -210 * M)  # receivables increased
        self.assertEqual(self.value(payload, "B03I_10", "balance", "p0"), 60 * M)    # inventories decreased
        self.assertEqual(self.value(payload, "B03I_14", "balance", "p0"), -5 * M)
        # parts II and III and the cash lines are the ones of the direct method
        self.assertEqual(self.value(payload, "B03I_30", "balance", "p0"), -60 * M)
        self.assertEqual(self.value(payload, "B03I_60", "balance", "p0"), 950 * M)
        self.assertEqual(self.value(payload, "B03I_70", "balance", "p0"), 957 * M)

    def test_indirect_is_a_variant_of_the_direct_report(self):
        self.assertEqual(self.indirect.root_report_id, self.direct)
        variants = self.direct._ledgerline_variants(self.company)
        self.assertEqual(set(variants.ids), {self.direct.id, self.indirect.id})

    def test_variant_header_names_the_indirect_method(self):
        """The title names the variant that is computed: the indirect method."""
        options = dict(self.year_options(2026), variant_id=self.indirect.id)
        payload = self.payload(self.direct, options)
        self.assertEqual(payload["report"]["id"], self.indirect.id)
        self.assertIn("(indirect method)", payload["report"]["name"])

    def test_direct_and_indirect_methods_agree(self):
        """AC-36.2: both methods of B03-DN give the same totals for the codes 20, 30 and 40.

        The borrowing costs need their tag: without it the income statement shows 0 for the
        code 24, so the indirect method counts the interest twice (in the profit before tax
        and in "borrowing costs paid") and the two methods differ by the interest.
        """
        tag = self.env["account.account.tag"].search(
            [("name", "=", "Borrowing costs"), ("applicability", "=", "accounts")], limit=1)
        if not tag:
            tag = self.env["account.account.tag"].create({
                "name": "Borrowing costs", "applicability": "accounts"})
        self.account("635").write({"tag_ids": [Command.link(tag.id)]})
        self.company.ledgerline_vn_borrowing_tag_id = tag.id
        direct = self.payload(self.direct, self.year_options(2026))
        indirect = self.payload(self.indirect, self.year_options(2026))
        for code_direct, code_indirect in (("B03D_20", "B03I_20"), ("B03D_30", "B03I_30"),
                                           ("B03D_40", "B03I_40"), ("B03D_50", "B03I_50")):
            self.assertEqual(
                self.value(direct, code_direct, "balance", "p0"),
                self.value(indirect, code_indirect, "balance", "p0"), code_indirect)
        self.assertFalse([w for w in indirect["warnings"]
                          if w["type"] in ("indirect_gap", "cash_control")])

    # F-06: only borrowing costs go to "interest paid" (04 / 14); the other payments through 242 and 335 are
    # payments for services, and the two methods keep agreeing.
    def _borrowing_tag(self):
        tag = self.env["account.account.tag"].create({"name": "Borrowing costs (F-06)", "applicability": "accounts"})
        self.company.ledgerline_vn_borrowing_tag_id = tag.id
        self.account("635").write({"tag_ids": [Command.link(tag.id)]})
        return tag

    def _both_methods(self):
        direct = self.payload(self.direct, self.year_options(2026))
        indirect = self.payload(self.indirect, self.year_options(2026))
        self.assertEqual(self.value(indirect, "B03I_20", "balance", "p0"), self.value(direct, "B03D_20", "balance", "p0"))
        return direct, indirect

    def test_prepaid_rent_is_not_interest_paid(self):
        self._borrowing_tag()
        self.entry("2026-08-01", ("242", 12, 0), ("112", 0, 12))
        direct, indirect = self._both_methods()
        self.assertEqual(self.value(direct, "B03D_04", "balance", "p0"), -5 * M)
        self.assertEqual(self.value(direct, "B03D_02", "balance", "p0"), -42 * M)
        self.assertEqual(self.value(indirect, "B03I_14", "balance", "p0"), -5 * M)

    def test_accrued_expense_paid_is_not_interest_paid(self):
        self._borrowing_tag()
        self.entry("2026-08-01", ("642", 6, 0), ("3351", 0, 6))
        self.entry("2026-09-01", ("3351", 6, 0), ("112", 0, 6))
        direct, indirect = self._both_methods()
        self.assertEqual(self.value(direct, "B03D_04", "balance", "p0"), -5 * M)
        self.assertEqual(self.value(indirect, "B03I_14", "balance", "p0"), -5 * M)

    def test_unpaid_accrued_expense_is_an_increase_in_payables(self):
        """Nợ 642 / Có 3351 not yet paid: no cash; the indirect method adds it back with the payables (11)."""
        self._borrowing_tag()
        before = self.value(self.payload(self.indirect, self.year_options(2026)), "B03I_11", "balance", "p0")
        self.entry("2026-12-20", ("642", 6, 0), ("3351", 0, 6))
        direct, indirect = self._both_methods()
        self.assertEqual(self.value(indirect, "B03I_11", "balance", "p0"), before + 6 * M)

    def test_accrued_interest_stays_out_of_the_payables(self):
        """Interest accrued on an account with the borrowing tag goes through 06 and 14, never through 11."""
        tag = self._borrowing_tag()
        self.env["account.account"].create({
            "code": "33513", "name": "Accrued interest", "account_type": "liability_current",
            "company_ids": [Command.set(self.company.ids)], "tag_ids": [Command.link(tag.id)]})
        self.entry("2026-08-01", ("635", 8, 0), ("33513", 0, 8))
        self.entry("2026-09-01", ("33513", 5, 0), ("112", 0, 5))
        direct, indirect = self._both_methods()
        self.assertEqual(self.value(direct, "B03D_04", "balance", "p0"), -10 * M)
        self.assertEqual(self.value(indirect, "B03I_14", "balance", "p0"), -10 * M)
