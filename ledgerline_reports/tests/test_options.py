# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo.tests import TransactionCase, tagged

from ..engine import dates, formulas, paging

D = datetime.date


def calendar_fy(day):
    return D(day.year, 1, 1), D(day.year, 12, 31)


def april_fy(day):
    start_year = day.year if day.month >= 4 else day.year - 1
    return D(start_year, 4, 1), D(start_year + 1, 3, 31)


@tagged("post_install", "-at_install")
class TestDates(TransactionCase):
    """BR-DS-01..07 with a calendar fiscal year and one ending on March 31."""

    def test_date_scopes(self):
        df, dt = D(2026, 4, 1), D(2026, 6, 30)
        cases = {
            "strict_range": ((df, dt), (df, dt)),
            "from_beginning": ((None, dt), (None, dt)),
            "from_fiscalyear": ((D(2026, 1, 1), dt), (D(2026, 4, 1), dt)),
            "to_beginning_of_fiscalyear": ((None, D(2025, 12, 31)), (None, D(2026, 3, 31))),
            "to_beginning_of_period": ((None, D(2026, 3, 31)), (None, D(2026, 3, 31))),
            "previous_return_period": ((D(2026, 1, 1), D(2026, 3, 31)), (D(2026, 1, 1), D(2026, 3, 31))),
        }
        for scope, (calendar, april) in cases.items():
            with self.subTest(scope=scope):
                self.assertEqual(dates.scope_interval(scope, df, dt, calendar_fy), calendar)
                self.assertEqual(dates.scope_interval(scope, df, dt, april_fy), april)

    def test_previous_return_period_shapes(self):
        """BR-DS-06: month -> previous month, custom -> same number of days before."""
        self.assertEqual(dates.scope_interval("previous_return_period", D(2026, 3, 1), D(2026, 3, 31), calendar_fy),
                         (D(2026, 2, 1), D(2026, 2, 28)))
        self.assertEqual(dates.scope_interval("previous_return_period", D(2026, 3, 5), D(2026, 3, 14), calendar_fy),
                         (D(2026, 2, 23), D(2026, 3, 4)))
        self.assertEqual(dates.scope_interval("previous_return_period", D(2026, 4, 1), D(2026, 6, 30), calendar_fy, "quarterly"),
                         (D(2026, 1, 1), D(2026, 3, 31)))

    def test_segments_cover_intervals(self):
        """ADR-T03: every interval is a run of segments, segments are disjoint."""
        intervals = [(None, D(2025, 12, 31)), (D(2026, 1, 1), D(2026, 3, 31)), (D(2026, 4, 1), D(2026, 6, 30)),
                     (D(2026, 1, 1), D(2026, 6, 30)), (D(2026, 1, 1), D(2025, 12, 31))]
        segments = dates.Segments.from_intervals(intervals)
        probe = [D(2024, 5, 1), D(2025, 12, 31), D(2026, 1, 1), D(2026, 3, 31), D(2026, 4, 1), D(2026, 6, 30)]
        for lo, hi in intervals:
            seg_range = segments.segments((lo, hi))
            for day in probe:
                inside = (lo is None or day >= lo) and day <= hi
                self.assertEqual(segments.segment_of(day) in seg_range, inside, (lo, hi, day))
        self.assertEqual(segments.date_max, D(2026, 6, 30))
        self.assertIsNone(segments.date_min)

    def test_presets_and_comparison(self):
        today = D(2026, 11, 17)
        self.assertEqual(dates.preset_period("this_month", today, calendar_fy), (D(2026, 11, 1), D(2026, 11, 30)))
        self.assertEqual(dates.preset_period("previous_quarter", today, calendar_fy), (D(2026, 7, 1), D(2026, 9, 30)))
        self.assertEqual(dates.preset_period("this_year", today, april_fy), (D(2026, 4, 1), D(2027, 3, 31)))
        self.assertEqual(dates.preset_period("previous_return_period", today, calendar_fy, "quarterly"),
                         (D(2026, 7, 1), D(2026, 9, 30)))
        periods = dates.comparison_periods(D(2026, 1, 1), D(2026, 3, 31), "previous", 2, calendar_fy)
        self.assertEqual(periods, [(D(2025, 10, 1), D(2025, 12, 31)), (D(2025, 7, 1), D(2025, 9, 30))])
        periods = dates.comparison_periods(D(2024, 2, 1), D(2024, 2, 29), "last_year", 1, calendar_fy)
        self.assertEqual(periods, [(D(2023, 2, 1), D(2023, 2, 28))])


@tagged("post_install", "-at_install")
class TestFormulas(TransactionCase):
    """BR-EN-02/03 parsing."""

    def test_account_codes(self):
        terms = formulas.parse_account_codes(r"131D + 331D - 3331\(33312)")
        self.assertEqual([(t["sign"], t["prefix"], t["excluded"], t["character"]) for t in terms],
                         [(1, "131", (), "D"), (1, "331", (), "D"), (-1, "3331", ("33312",), "")])
        self.assertTrue(formulas.code_matches("333110", terms[2]))
        self.assertFalse(formulas.code_matches("333120", terms[2]))
        tag = formulas.parse_account_codes("tag(account.account_tag_operating)")[0]
        self.assertEqual(tag["tag"], "account.account_tag_operating")

    def test_aggregation_evaluation(self):
        values = {("2324", "amount_untaxed_0"): 10.0, ("A", "balance"): 4.0, ("B", "x"): 2.0}
        tokens = formulas.tokenize("2324.amount_untaxed_0 + -A.balance * (B.x + 1) / 2 - 1.5e1")
        self.assertAlmostEqual(formulas.evaluate(tokens, values.__getitem__), 10.0 - 6.0 - 15.0)
        with self.assertRaises(formulas.ZeroDivision):
            formulas.evaluate(formulas.tokenize("A.balance / 0"), values.__getitem__)
        with self.assertRaises(formulas.FormulaError):
            formulas.evaluate(formulas.tokenize("A.balance + "), values.__getitem__)

    def test_subformulas(self):
        parse = formulas.parse_aggregation_subformula
        self.assertEqual(parse("if_above(EUR(0))"), {"kind": "if_above", "currency": "EUR", "amount": 0.0})
        self.assertEqual(parse("if_other_expr_below(L1.balance, JPY(2))")["kind"], "if_other_expr_below")
        self.assertEqual(parse("if_between(CUR(1), CUR(5))")["kind"], "if_between")
        self.assertEqual(parse("round(-3, DOWN)"), {"kind": "round", "digits": -3, "method": "DOWN"})
        self.assertEqual(parse("cross_report(l10n_x.report, force_date_scope)")["force_date_scope"], True)
        self.assertEqual(parse("ignore_zero_division")["kind"], "ignore_zero_division")
        self.assertEqual(parse("False")["kind"], "none")
        self.assertEqual(parse("whatever(1)")["kind"], "unsupported")
        self.assertEqual(formulas.parse_external("most_recent", "editable;rounding=2")[0], "most_recent")
        self.assertIsNone(formulas.parse_external("recent", "")[0])

    def test_running_balance_backwards(self):
        rows = [{"balance": 1.0}, {"balance": 2.0}, {"balance": 3.0}]
        paging.attach_running_balance(rows, direction="last", end_balance=10.0)
        self.assertEqual([r["rb"] for r in rows], [5.0, 7.0, 10.0])
