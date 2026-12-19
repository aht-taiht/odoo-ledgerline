# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.addons.l10n_vn_tt99_statements.handlers import vn_b09
from odoo.tests import tagged

from .b09_ledger import B09Ledger
from .common import M


@tagged("post_install", "-at_install")
class TestB09(B09Ledger):
    """B09-DN notes: balances at the report date (not movements), tied to B01-DN / B02-DN. The ledger is in ``b09_ledger``."""

    # ------------------------------------------------------------------ #
    # Shape
    # ------------------------------------------------------------------ #
    def test_report_shape(self):
        self.assertEqual(self.b09.availability_condition, "coa")
        self.assertEqual(self.b09.chart_template, "vn")
        self.assertEqual(self.b09.ledgerline_handler, "ledgerline.handler.vn.b09")
        payload = self.p()
        self.assertEqual([g["key"] for g in payload["column_groups"]], ["p0", "p1"])
        labels = [(c["group_key"], c["expression_label"]) for c in payload["columns"]]
        self.assertEqual(labels, [("p0", "code"), ("p0", "info"), ("p0", "balance"), ("p1", "balance")])
        self.assertEqual(payload["column_groups"][1]["date_to"], "2025-12-31")

    def test_notes_carry_the_code_of_the_line_they_detail(self):
        payload = self.p()
        self.assertEqual(self.value(payload, "B09_C1", "code"), "110")
        self.assertEqual(self.value(payload, "B09_E5", "code"), "60")

    # ------------------------------------------------------------------ #
    # Balances at the date, not movements of the period
    # ------------------------------------------------------------------ #
    def test_cash_is_the_balance_at_the_date(self):
        """The old B09 added up the movements of the period: a balance carried from the year before was lost."""
        payload = self.p()
        self.assertRow(payload, "B09_C1_1", 32, 30)       # cash on hand: 2 in 2026 on top of 30 carried
        self.assertRow(payload, "B09_C1_2", 1198, 984)
        self.assertRow(payload, "B09_C1_3", 5, 5)
        self.assertRow(payload, "B09_C1_4", 25, 25)
        self.assertRow(payload, "B09_C1", 1260, 1044)

    def test_a_quarter_still_shows_the_balance_at_its_last_day(self):
        payload = self.payload(self.b09, {"period": {"preset": "custom", "date_from": "2026-10-01",
                                                      "date_to": "2026-12-31"}})
        self.assertRow(payload, "B09_C1_1", 32, 30)

    def test_inventories_by_account(self):
        payload = self.p()
        for code, current, previous in (
                ("B09_C2_1", 11, 11), ("B09_C2_2", 40, 40), ("B09_C2_3", 7, 7), ("B09_C2_4", 8, 8),
                ("B09_C2_5", 9, 9), ("B09_C2_6", 40, 100), ("B09_C2_7", 3, 3), ("B09_C2_8", 2, 2),
                ("B09_C2_9", -6, -6), ("B09_C2", 114, 174)):
            self.assertRow(payload, code, current, previous)

    def test_fixed_assets_and_investment_property(self):
        payload = self.p()
        self.assertRow(payload, "B09_C3_1", 140, 80)
        self.assertRow(payload, "B09_C3_2", -10, -10)
        self.assertRow(payload, "B09_C3_5", 20, 20)
        self.assertRow(payload, "B09_C3_6", -4, -4)
        self.assertRow(payload, "B09_C3", 146, 86)
        self.assertRow(payload, "B09_C4", 45, 45)

    def test_taxes_payable_by_kind_and_receivable(self):
        payload = self.p()
        self.assertRow(payload, "B09_D2_1", 30, 0)        # VAT 3331
        self.assertRow(payload, "B09_D2_2", 8, 0)         # special consumption 3332 (short 6 + long 2)
        self.assertRow(payload, "B09_D2_4", 26, 0)        # corporate income tax 3334
        self.assertRow(payload, "B09_D2_5", 4, 0)
        self.assertRow(payload, "B09_D2_8", 3, 0)
        self.assertRow(payload, "B09_D2", 71, 0)
        self.assertRow(payload, "B09_D3", 5, 0)           # overpaid fees, a receivable from the State

    def test_equity_total_is_the_same_wherever_the_year_result_sits(self):
        """420a + 420b is the profit of every year not distributed: 50 M at the end of 2025, 110 M at the end of 2026."""
        payload = self.p()
        self.assertRow(payload, "B09_D4", 1409, 1349)

    # ------------------------------------------------------------------ #
    # Income statement notes: the closing entries are left out
    # ------------------------------------------------------------------ #
    def test_income_notes_of_the_year(self):
        payload = self.p()
        self.assertRow(payload, "B09_E1_1", 300, 150)
        self.assertRow(payload, "B09_E1_2", 10, 0)
        self.assertRow(payload, "B09_E1", 290, 150)
        self.assertRow(payload, "B09_E2", 10, 0)
        self.assertRow(payload, "B09_E3", 223, 100)
        self.assertRow(payload, "B09_E4", 17, 0)
        self.assertRow(payload, "B09_E5_1", 77, 50)
        self.assertRow(payload, "B09_E5", 60, 50)

    def test_closed_year_keeps_its_income(self):
        """2025 was closed on 31/12/2025: revenue 150 M must not be cancelled by the closing entry."""
        payload = self.p(2025)
        self.assertEqual(self.value(payload, "B09_E1_1", "balance", "p0"), 150 * M)
        self.assertEqual(self.value(payload, "B09_E5", "balance", "p0"), 50 * M)

    # ------------------------------------------------------------------ #
    # Every note ties to the statement it details
    # ------------------------------------------------------------------ #
    def _check_ties(self, year):
        """Every note equals the sum of the statement lines it details, for the year and for the year before."""
        payload = self.p(year)
        b01 = {"p0": self.payload(self.b01, self.as_of(f"{year}-12-31")),
               "p1": self.payload(self.b01, self.as_of(f"{year - 1}-12-31"))}
        b02 = self.payload(self.b02, self.year_options(year))
        codes = {line["code"] for line in payload["lines"] if line.get("code")}
        for b09_code, (kind, targets) in vn_b09.TIES.items():
            self.assertIn(b09_code, codes)
            for group in ("p0", "p1"):
                if kind == "b01":
                    expected = sum(self.value(b01[group], target, "balance") for target in targets)
                else:
                    expected = sum(self.value(b02, target, "balance", group) for target in targets)
                self.assertEqual(self.value(payload, b09_code, "balance", group), expected, f"{b09_code} {group}")

    def test_every_note_ties_to_the_statement(self):
        self.assertGreaterEqual(len(vn_b09.TIES), 15)
        self._check_ties(2026)

    def test_notes_tie_in_the_closed_year_too(self):
        """2025: B01 at 31/12/2025 and 31/12/2024, B02 of 2025 with the closing entries left out."""
        self._check_ties(2025)

    def test_consistent_ledger_has_no_tie_warning(self):
        warnings = {w["type"] for w in self.p()["warnings"]}
        self.assertNotIn("note_tie", warnings)

    def test_a_note_that_differs_from_its_line_is_flagged(self):
        """The control compares the note with the statement it details; a wrong pairing shows as a warning."""
        wrong = dict(vn_b09.TIES, B09_C1=("b01", ["B01_131"]))
        with mock.patch.object(vn_b09, "TIES", wrong):
            payload = self.p()
        warnings = [w for w in payload["warnings"] if w["type"] == "note_tie"]
        self.assertEqual(len(warnings), 2, "one per period: the year and the year before")
        for warning in warnings:
            self.assertIn("1. Cash and cash equivalents", warning["message"])
            self.assertIn("B01-DN", warning["message"])

    # ------------------------------------------------------------------ #
    # Text rows come from the company, not from the code
    # ------------------------------------------------------------------ #
    def test_company_information(self):
        payload = self.p()
        self.assertEqual(self.value(payload, "B09_A1", "info"), self.company.name)
        self.assertEqual(self.value(payload, "B09_A2", "info"), "0312345678")
        self.assertEqual(self.value(payload, "B09_A3", "info"), "12 Nguyen Hue")
        self.assertEqual(self.value(payload, "B09_A4", "info"), "+84 28 3822 0000")
        self.assertEqual(self.value(payload, "B09_A5", "info"), "ketoan@example.vn")

    def test_policies_are_not_invented(self):
        """FIFO and straight line were written into the old report for every company."""
        payload = self.p()
        self.assertEqual(self.value(payload, "B09_B1", "info"), "VND")
        self.assertEqual(self.value(payload, "B09_B2", "info"), "01/01 - 31/12")
        for code in ("B09_B3", "B09_B4", "B09_B5"):
            self.assertFalse(self.value(payload, code, "info"), code)
        types = {w["type"]: w["message"] for w in payload["warnings"]}
        self.assertIn("policy_missing", types)

    def test_policies_entered_in_the_settings_are_printed(self):
        self.company.write({
            "ledgerline_vn_policy_method": "Perpetual",
            "ledgerline_vn_policy_inventory": "Weighted average",
            "ledgerline_vn_policy_depreciation": "Straight line",
        })
        payload = self.p()
        self.assertEqual(self.value(payload, "B09_B3", "info"), "Perpetual")
        self.assertEqual(self.value(payload, "B09_B4", "info"), "Weighted average")
        self.assertEqual(self.value(payload, "B09_B5", "info"), "Straight line")
        self.assertNotIn("policy_missing", {w["type"] for w in payload["warnings"]})
