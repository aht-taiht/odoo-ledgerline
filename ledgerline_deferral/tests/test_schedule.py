# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo.tests import TransactionCase, tagged

from ..services.schedule import compute_schedule

D = datetime.date


@tagged("post_install", "-at_install")
class TestDeferralSchedule(TransactionCase):

    def _sum(self, schedule):
        return round(sum(amount for _date, amount in schedule), 2)

    def test_month_method_example(self):
        """BR-DF-03/04: the worked example of `05` §17.3."""
        schedule = compute_schedule(
            12000.0, D(2027, 1, 15), D(2028, 1, 14), "month", "month")
        self.assertEqual(len(schedule), 13)
        self.assertEqual(schedule[0][0], D(2027, 1, 31))
        self.assertEqual(schedule[0][1], 548.39)
        self.assertEqual(schedule[-1][0], D(2028, 1, 31))
        self.assertAlmostEqual(schedule[-1][1], 451.61, places=2)
        self.assertEqual(self._sum(schedule), 12000.0)

    def test_full_months_method_example(self):
        schedule = compute_schedule(
            12000.0, D(2027, 1, 15), D(2028, 1, 14), "full_months", "month")
        self.assertEqual(len(schedule), 13)
        self.assertEqual(schedule[0][1], 923.08)
        self.assertAlmostEqual(schedule[-1][1], 923.04, places=2)
        self.assertEqual(self._sum(schedule), 12000.0)

    def test_days_method_example(self):
        schedule = compute_schedule(
            12000.0, D(2027, 1, 15), D(2028, 1, 14), "day", "month")
        self.assertEqual(schedule[0][1], 558.90)
        self.assertEqual(sum(1 for _d, _a in schedule), 13)
        self.assertEqual(self._sum(schedule), 12000.0)

    def test_quarterly_periods_follow_fiscal_year(self):
        schedule = compute_schedule(
            1200.0, D(2024, 4, 1), D(2025, 3, 31), "month", "quarter",
            fiscal_year_last=(3, 31))
        self.assertEqual([date for date, _amount in schedule], [
            D(2024, 6, 30), D(2024, 9, 30), D(2024, 12, 31), D(2025, 3, 31)])
        self.assertEqual([amount for _date, amount in schedule], [300.0] * 4)

    def test_yearly_periods_follow_fiscal_year(self):
        schedule = compute_schedule(
            1200.0, D(2024, 4, 15), D(2025, 3, 31), "month", "year",
            fiscal_year_last=(3, 31))
        self.assertEqual(schedule, [(D(2025, 3, 31), 1200.0)])

    def test_single_day(self):
        self.assertEqual(
            compute_schedule(100.0, D(2024, 6, 2), D(2024, 6, 2), "month", "month"),
            [(D(2024, 6, 30), 100.0)],
        )

    def test_leap_day(self):
        schedule = compute_schedule(
            100.0, D(2024, 2, 1), D(2024, 2, 29), "day", "month")
        self.assertEqual(schedule, [(D(2024, 2, 29), 100.0)])

    def test_negative_amount_credit_note(self):
        schedule = compute_schedule(-1200.0, D(2024, 1, 1), D(2024, 2, 29), "month", "month")
        self.assertEqual([amount for _date, amount in schedule], [-600.0, -600.0])

    def test_rounding_goes_to_last_period(self):
        schedule = compute_schedule(100.0, D(2024, 1, 1), D(2024, 3, 31), "month", "month")
        self.assertEqual(self._sum(schedule), 100.0)
        self.assertEqual(sum(amount for _date, amount in schedule[:-1]), 66.66)
        self.assertEqual(schedule[-1][1], 33.34)

    def test_cross_fiscal_year_days(self):
        schedule = compute_schedule(
            1000.0, D(2024, 1, 1), D(2025, 6, 30), "day", "year",
            fiscal_year_last=(3, 31))
        self.assertEqual(len(schedule), 3)
        self.assertEqual(self._sum(schedule), 1000.0)

    def test_invalid_range(self):
        self.assertEqual(compute_schedule(100.0, D(2024, 2, 1), D(2024, 1, 1)), [])
