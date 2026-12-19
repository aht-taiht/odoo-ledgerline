# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, TaxCommon


@tagged("post_install", "-at_install")
class TestCit(TaxCommon):
    """Corporate income tax, provisional and final: income and costs of the period without the closing entries, manual
    adjustments, rate from the revenue of the previous calendar year, tax paid on 3334."""

    def cit(self, xmlid="vn_tax_cit_final", year=2026):
        return self.payload(xmlid, self.year_options(year))

    def figure(self, payload, code):
        return self.value(payload, code, "balance")

    def test_reports_are_declared(self):
        for xmlid in ("vn_tax_cit_provisional", "vn_tax_cit_final"):
            report = self.tax_report(xmlid)
            self.assertEqual(report.availability_condition, "coa", xmlid)
            self.assertEqual(report.ledgerline_handler, "ledgerline.handler.vn.cit", xmlid)

    def test_income_costs_and_profit(self):
        payload = self.cit()
        for code, amount in {"CIT_01": 300, "CIT_02": 0, "CIT_03": 2, "CIT_04": 302, "CIT_05": 180, "CIT_06": 5,
                             "CIT_07": 0, "CIT_08": 20, "CIT_09": 0, "CIT_10": 205, "CIT_11": 97}.items():
            self.assertEqual(self.figure(payload, code), amount * M, code)

    def test_tax_at_the_rate_of_a_small_company(self):
        """2025 revenue 150 M (closing entries left out) is under 3.000 M: 15%; 97 M * 15% = 14,55 M."""
        payload = self.cit()
        self.assertEqual(self.figure(payload, "CIT_14"), 97 * M)
        self.assertAlmostEqual(self.figure(payload, "CIT_15"), 0.15)
        self.assertEqual(self.figure(payload, "CIT_16"), 14_550_000)
        self.assertEqual(self.figure(payload, "CIT_18"), 14_550_000)

    def test_provisional_stops_at_the_tax_computed(self):
        payload = self.cit("vn_tax_cit_provisional")
        self.assertEqual(self.figure(payload, "CIT_16"), 14_550_000)
        self.assertNotIn("CIT_18", {line.get("code") for line in payload["lines"]})

    def test_closed_year_keeps_its_income(self):
        """2025 is closed: the closing entries are not in the income and costs (150 M of sales, 50 M of profit)."""
        payload = self.cit(year=2025)
        self.assertEqual(self.figure(payload, "CIT_01"), 150 * M)
        self.assertEqual(self.figure(payload, "CIT_11"), 50 * M)

    def _rate_for_revenue(self, revenue_millions):
        self.entry("2025-06-01", ("1311", revenue_millions, 0, self.partner_b), ("511", 0, revenue_millions))
        return self.figure(self.cit(), "CIT_15")

    def test_rate_bands_follow_the_revenue_of_the_year_before(self):
        # 2025 already has 150 M: 2.850 M more gives exactly 3.000 M (15%), one more million gives 17%, 50.000 M gives 20%
        self.assertAlmostEqual(self._rate_for_revenue(2850), 0.15)

    def test_rate_just_above_the_first_band(self):
        self.assertAlmostEqual(self._rate_for_revenue(2851), 0.17)

    def test_rate_of_a_large_company(self):
        self.assertAlmostEqual(self._rate_for_revenue(50_000), 0.20)

    def test_a_company_can_set_its_own_rate(self):
        """Option O1: the bands of Law 67/2025 art. 10 do not apply to every company (a new company uses its expected
        revenue, a subsidiary or a related company may be excluded, incentives): the company may set the rate."""
        self.company.write({"ledgerline_vn_cit_rate_mode": "fixed", "ledgerline_vn_cit_rate": 20.0})
        payload = self.cit()
        self.assertAlmostEqual(self.figure(payload, "CIT_15"), 0.20)
        self.assertEqual(self.figure(payload, "CIT_16"), 19_400_000)   # 97 M * 20%

    def test_the_rate_follows_the_revenue_by_default(self):
        self.assertEqual(self.company.ledgerline_vn_cit_rate_mode, "revenue")
        self.assertAlmostEqual(self.figure(self.cit(), "CIT_15"), 0.15)

    def test_a_rate_set_by_the_company_must_be_a_percentage(self):
        from odoo.exceptions import ValidationError
        for rate in (-1.0, 101.0):
            with self.assertRaises(ValidationError):
                self.company.write({"ledgerline_vn_cit_rate_mode": "fixed", "ledgerline_vn_cit_rate": rate})

    def test_adjustments_typed_in_the_report(self):
        """Non-deductible costs (CIT_12) raise and exempt income (CIT_13) lowers the taxable income."""
        options = self.year_options(2026)
        report = self.tax_report("vn_tax_cit_final")
        payload = self.payload(report, options)
        for code, amount in (("CIT_12", 10 * M), ("CIT_13", 2 * M)):
            line = self.group(payload, code)
            report.ledgerline_set_external_value(options, line["id"], "p0:balance", amount)
        payload = self.payload(report, options)
        self.assertEqual(self.figure(payload, "CIT_14"), 105 * M)
        self.assertEqual(self.figure(payload, "CIT_16"), 15_750_000)

    def test_tax_paid_is_the_debit_of_3334_not_the_deferred_asset(self):
        self.entry("2026-09-01", ("3334", 5, 0), ("112", 0, 5))
        self.entry("2026-09-02", ("243", 3, 0), ("112", 0, 3))
        payload = self.cit()
        self.assertEqual(self.figure(payload, "CIT_17"), 5 * M)
        self.assertEqual(self.figure(payload, "CIT_18"), 14_550_000 - 5 * M)

    def test_a_loss_is_taxed_at_zero(self):
        self.entry("2026-10-01", ("642", 400, 0), ("112", 0, 400))
        payload = self.cit()
        self.assertLess(self.figure(payload, "CIT_14"), 0)
        self.assertEqual(self.figure(payload, "CIT_16"), 0)

    # -- the rate is shown as a percentage, not as an amount of dong ------------------------------------------------
    def _rate_line(self, lines):
        return next(line for line in lines if line.get("code") == "CIT_15")

    def test_the_rate_cell_says_it_is_a_percentage(self):
        """The rate sits in the Amount column (monetary): its cell carries its own type, so the screen and the
        exports show 15.0% and not 0 (0.15 rounded to the dong)."""
        payload = self.cit()
        index = next(i for i, c in enumerate(payload["columns"]) if c["expression_label"] == "balance")
        self.assertEqual(self._rate_line(payload["lines"])["ft"], {index: "percentage"})

    def test_the_rate_row_of_an_export_says_it_is_a_percentage(self):
        from odoo.addons.ledgerline_reports.engine import export
        source = export.ExportSource(self.tax_report("vn_tax_cit_final"), self.year_options(2026))
        index = next(i for i, c in enumerate(source.columns) if c["expression_label"] == "balance")
        row = next(r for r in source.iter_rows() if r["group"].get("code") == "CIT_15")
        self.assertEqual(export.cell_figure_type(row, index, source.columns[index]), "percentage")
        amount = next(r for r in source.iter_rows() if r["group"].get("code") == "CIT_14")
        self.assertEqual(export.cell_figure_type(amount, index, source.columns[index]), "monetary")
