# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, TaxCommon


@tagged("post_install", "-at_install")
class TestPit(TaxCommon):
    """Personal income tax withheld: what the ledger holds on 3335 (the payroll declaration itself needs payroll)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.entry("2025-12-20", ("334", 4, 0, cls.partner_e), ("3335", 0, 4, cls.partner_e))
        cls.entry("2026-03-31", ("334", 6, 0, cls.partner_e), ("3335", 0, 6, cls.partner_e))
        cls.entry("2026-04-15", ("3335", 5, 0), ("112", 0, 5))

    def test_report_is_declared(self):
        report = self.tax_report("vn_tax_pit_summary")
        self.assertEqual(report.availability_condition, "coa")

    def test_withheld_paid_and_payable(self):
        payload = self.payload("vn_tax_pit_summary", self.year_options(2026))
        figures = {code: self.value(payload, code, "balance") for code in ("PIT_01", "PIT_02", "PIT_03", "PIT_04")}
        self.assertEqual(figures, {"PIT_01": 4 * M, "PIT_02": 6 * M, "PIT_03": 5 * M, "PIT_04": 5 * M})

    def test_payable_is_opening_plus_withheld_minus_paid(self):
        payload = self.payload("vn_tax_pit_summary", self.year_options(2026))
        self.assertEqual(self.value(payload, "PIT_04", "balance"),
                         self.value(payload, "PIT_01", "balance") + self.value(payload, "PIT_02", "balance")
                         - self.value(payload, "PIT_03", "balance"))
