# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from . import legacy_b09 as legacy
from .b09_ledger import B09Ledger
from .common import M


@tagged("post_install", "-at_install")
class TestB09AgainstTheOldReport(B09Ledger):
    """Phase 1 gate: the figures of the new notes against the old B09-DN of ``l10n_vn_tt99_reports`` on the same ledger.

    Every difference is either explained here or a bug of the old report; nothing is left unexplained.
    """

    def old(self, date_from=None, date_to=None):
        return legacy.notes(legacy.prefix_balances(self.env, self.company, date_from, date_to))

    def new(self, code, year=2026, group="p0"):
        return self.value(self.p(year), code, "balance", group)

    # ------------------------------------------------------------------ #
    # What agrees
    # ------------------------------------------------------------------ #
    def test_income_notes_agree_for_a_year_not_closed(self):
        old = self.old("2026-01-01", "2026-12-31")
        for key, code in (("sales", "B09_E1_1"), ("net_revenue", "B09_E1"), ("financial_income", "B09_E2_2"),
                          ("other_income", "B09_E2_3"), ("cogs", "B09_E3_1"), ("financial_cost", "B09_E3_2"),
                          ("selling", "B09_E3_3"), ("admin", "B09_E3_4"), ("other_cost", "B09_E3_5"),
                          ("profit_before_tax", "B09_E5_1"), ("income_tax", "B09_E4_1")):
            self.assertEqual(self.new(code), old[key], f"{key} / {code}")
        self.assertEqual(old["profit_before_tax"], 77 * M)

    def test_balances_agree_when_the_old_formula_gets_the_whole_history(self):
        """The old formula is right for a balance if it is given every item up to the date, which it is not."""
        old = self.old(None, "2026-12-31")
        self.assertEqual(self.new("B09_C1_1"), old["cash_111"])
        self.assertEqual(self.new("B09_C1_2"), old["cash_112"])
        for index, account in enumerate(range(151, 159), 1):
            self.assertEqual(self.new(f"B09_C2_{index}"), old[f"stock_{account}"], str(account))

    # ------------------------------------------------------------------ #
    # What differs, and why
    # ------------------------------------------------------------------ #
    def test_old_report_adds_the_movements_of_the_period_not_the_balance(self):
        """Cash on hand: 2 M moved in 2026, 30 M were carried from 2025. The old note shows 2 M; the balance is 32 M."""
        in_year = self.old("2026-01-01", "2026-12-31")
        carried = self.old(None, "2025-12-31")
        self.assertEqual(in_year["cash_111"], 2 * M)
        self.assertEqual(self.new("B09_C1_1"), 32 * M)
        self.assertEqual(self.new("B09_C1_1"), in_year["cash_111"] + carried["cash_111"])
        self.assertEqual(self.new("B09_C2_6"), in_year["stock_156"] + carried["stock_156"])     # goods: -140 + 120 + 100 - 40

    def test_old_report_cancels_the_revenue_of_a_closed_year(self):
        """2025 was closed: the closing entry cancels 511 in the period. The note must show 150 M, the old shows 0."""
        old = self.old("2025-01-01", "2025-12-31")
        self.assertEqual(old["sales"], 0)
        self.assertEqual(self.new("B09_E1_1", 2025), 150 * M)
        self.assertEqual(old["profit_before_tax"], 0)
        self.assertEqual(self.new("B09_E5_1", 2025), 50 * M)

    def test_old_report_leaves_out_the_deferred_income_tax(self):
        """Profit after tax: 77 - 15 (8211) = 62 M for the old report, which does not read 8212; the new one: 60 M."""
        old = self.old("2026-01-01", "2026-12-31")
        self.assertEqual(old["profit_after_tax"], 62 * M)
        self.assertEqual(self.new("B09_E5"), 60 * M)
        self.assertEqual(old["profit_after_tax"] - self.new("B09_E5"), 2 * M)

    def test_old_report_adds_the_accumulated_depreciation(self):
        """Net value = cost - accumulated depreciation, but the depreciation is a credit (negative) and is subtracted."""
        old = self.old(None, "2026-12-31")
        self.assertEqual(old["investment_property_net"], 55 * M)       # 50 - (-5)
        self.assertEqual(self.new("B09_C4"), 45 * M)                    # 50 - 5
        self.assertEqual(old["fixed_assets_net"], 14 * M)               # no 4-digit asset account here: 0 - (-14)
        self.assertEqual(self.new("B09_C3"), 146 * M)

    def test_old_report_shows_equity_as_a_negative_figure(self):
        """Credits are negative in the old arithmetic and equity is not turned round (only 419 is, the wrong way)."""
        old = self.old(None, "2026-12-31")
        self.assertLess(old["equity_total"], 0)
        self.assertEqual(old["equity_total"], -1361 * M)                # 1265 + 15 + 12 + 13 + 50 + 6, all credits
        self.assertGreater(self.new("B09_D4"), 0)

    def test_old_total_of_stock_leaves_out_the_provision(self):
        old = self.old(None, "2026-12-31")
        self.assertEqual(old["stock_total"], 120 * M)
        self.assertEqual(self.new("B09_C2"), old["stock_total"] - 6 * M)   # the provision of 2294, which B01 deducts
