# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import Command
from odoo.tests import tagged
from odoo.tools import SQL

from .common import LedgerlineCommon

D = datetime.date


@tagged("post_install", "-at_install")
class TestDefinitionEngine(LedgerlineCommon):
    """BR-EN-01..13 on a report definition built in the test, checked against SQL."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.ledgerline_cache_enabled = False
        country = cls.company.account_fiscal_country_id or cls.env.ref("base.us")
        cls.tag = cls.env["account.account.tag"].create({
            "name": "LLTAG1", "applicability": "taxes", "country_id": country.id})
        tagged_move = cls.env["account.move"].create({
            "journal_id": cls.journal_misc.id,
            "date": "2025-03-10",
            "line_ids": [
                Command.create({"account_id": cls.acc_revenue.id, "credit": 300.0, "tax_tag_ids": [Command.set(cls.tag.ids)]}),
                Command.create({"account_id": cls.acc_receivable.id, "debit": 300.0}),
            ],
        })
        tagged_move.action_post()
        cls.partner0 = cls.partners[0]
        rec_code = cls.acc_receivable.code
        pay_code = cls.acc_payable.code

        def expr(label, engine, formula, subformula=False, date_scope="strict_range", figure_type=False):
            vals = {"label": label, "engine": engine, "formula": formula, "date_scope": date_scope}
            if subformula:
                vals["subformula"] = subformula
            if figure_type:
                vals["figure_type"] = figure_type
            return Command.create(vals)

        def line(code, name, *expressions, **extra):
            return Command.create(dict({"name": name, "code": code, "expression_ids": list(expressions)}, **extra))

        cls.report = cls.env["account.report"].create({
            "name": "LL engine test",
            "country_id": country.id,
            "availability_condition": "always",
            "filter_date_range": True,
            "filter_period_comparison": True,
            "filter_show_draft": True,
            "column_ids": [Command.create({"name": "Balance", "expression_label": "balance"})],
            "line_ids": [
                line("REC", "Receivable", expr("balance", "account_codes", rec_code)),
                line("PAYC", "Payable credit", expr("balance", "account_codes", f"{pay_code}C")),
                line("PAYD", "Payable debit", expr("balance", "account_codes", f"-{pay_code}D")),
                line("BANKALL", "Bank from beginning", expr("balance", "account_codes", cls.acc_bank.code, date_scope="from_beginning")),
                line("OPEN", "Bank before period", expr("balance", "account_codes", cls.acc_bank.code, date_scope="to_beginning_of_period")),
                line("FYTD", "Revenue from FY", expr("balance", "account_codes", cls.acc_revenue.code, date_scope="from_fiscalyear")),
                line("PREVFY", "Revenue before FY", expr("balance", "account_codes", cls.acc_revenue.code, date_scope="to_beginning_of_fiscalyear")),
                line("PRP", "Revenue previous return period", expr("balance", "account_codes", cls.acc_revenue.code, date_scope="previous_return_period")),
                line("CASH", "Cash type (pushed down)", expr("balance", "domain", "[('account_id.account_type', '=', 'asset_cash')]", "sum")),
                line("P0", "Partner 0 (line domain)", expr("balance", "domain", f"[('partner_id', '=', {cls.partner0.id})]", "-sum")),
                line("CNT", "Bank journal rows", expr("balance", "domain", f"[('journal_id', '=', {cls.journal_bank.id})]", "count_rows")),
                line("POS", "Receivable if positive", expr("balance", "domain", f"[('account_id', '=', {cls.acc_receivable.id})]", "sum_if_neg")),
                line("TAG", "Tagged", expr("balance", "tax_tags", "-LLTAG1")),
                line("EXT", "External", expr("balance", "external", "sum")),
                line("EXTR", "External recent", expr("balance", "external", "most_recent", "editable;rounding=0")),
                line("TXT", "Text", expr("balance", "text", "[21]", figure_type="string")),
                line("CUS", "Custom", expr("balance", "custom", "_unknown_engine")),
                line("REF", "Reference", expr("balance", "reference", "res.partner")),
                line("AGG", "Aggregation", expr("balance", "aggregation", "REC.balance + 2 * CASH.balance - (EXT.balance / 2)")),
                line("DIV", "Division by zero", expr("balance", "aggregation", "REC.balance / CNT2.balance")),
                line("CNT2", "Zero", expr("balance", "account_codes", "ZZZZZZ")),
                line("DIVI", "Division ignored", expr("balance", "aggregation", "REC.balance / CNT2.balance", "ignore_zero_division")),
                line("CYC1", "Cycle 1", expr("balance", "aggregation", "CYC2.balance + 1")),
                line("CYC2", "Cycle 2", expr("balance", "aggregation", "CYC1.balance + 1")),
                line("ABOVE", "If above", expr("balance", "aggregation", "REC.balance", f"if_above({cls.company.currency_id.name}(1000000000))")),
                line("BELOW", "If below", expr("balance", "aggregation", "REC.balance", f"if_below({cls.company.currency_id.name}(1000000000))")),
                line("OTHER", "If other above", expr("balance", "aggregation", "CASH.balance", f"if_other_expr_above(REC.balance, {cls.company.currency_id.name}(-1000000000))")),
                line("RND", "Round down hundreds", expr("balance", "aggregation", "REC.balance", "round(-2, DOWN)")),
                line("BADCUR", "Unknown currency", expr("balance", "aggregation", "REC.balance", "if_above(QQQ(0))")),
                line("BADSUB", "Unknown subformula", expr("balance", "aggregation", "REC.balance", "frobnicate(1)")),
                line("UNKNOWN", "Unknown term", expr("balance", "aggregation", "NOPE.balance + 1")),
                line("GB", "Grouped by partner", expr("balance", "account_codes", rec_code), groupby="partner_id", foldability="foldable"),
                line("PARENT", "Parent", expr("balance", "aggregation", "sum_children")),
            ],
        })
        parent = cls.report.line_ids.filtered(lambda l: l.code == "PARENT")
        cls.env["account.report.line"].create([
            {"name": "Child A", "code": "CHA", "parent_id": parent.id, "report_id": cls.report.id,
             "expression_ids": [expr("balance", "account_codes", rec_code)]},
            {"name": "Child B", "code": "CHB", "parent_id": parent.id, "report_id": cls.report.id,
             "expression_ids": [expr("balance", "account_codes", pay_code)]},
        ])
        ext_expr = cls.report.line_ids.filtered(lambda l: l.code == "EXT").expression_ids
        recent_expr = cls.report.line_ids.filtered(lambda l: l.code == "EXTR").expression_ids
        cls.env["account.report.external.value"].create([
            {"name": "e1", "value": 40.0, "date": "2025-02-01", "target_report_expression_id": ext_expr.id},
            {"name": "e2", "value": 60.0, "date": "2025-11-30", "target_report_expression_id": ext_expr.id},
            {"name": "e3", "value": 500.0, "date": "2026-01-01", "target_report_expression_id": ext_expr.id},
            {"name": "r1", "value": 10.4, "date": "2025-03-01", "target_report_expression_id": recent_expr.id},
            {"name": "r2", "value": 20.6, "date": "2025-06-01", "target_report_expression_id": recent_expr.id},
        ])
        cls.cross = cls.env["account.report"].create({
            "name": "LL cross",
            "filter_date_range": True,
            "column_ids": [Command.create({"name": "Balance", "expression_label": "balance"})],
            "line_ids": [
                line("X1", "Cross", expr("balance", "aggregation", "REC.balance * 10", f"cross_report({cls.report.id})")),
                line("X2", "Cross forced", expr("balance", "aggregation", "REC.balance", f"cross_report({cls.report.id}, force_date_scope)",
                                                 date_scope="from_beginning")),
            ],
        })

    # ------------------------------------------------------------------ #
    def compute(self, report=None, **options):
        report = report or self.report
        payload = report.ledgerline_get_report(self.year_options(2025, **options))
        values = {}
        flags = {}
        for line in payload["lines"]:
            code = line.get("code")
            key = code or line["id"]
            values[key] = line["v"]
            flags[key] = line["fl"]
        return payload, values, flags

    def flag_names(self, flags, code, index=0):
        return [flag for flag, _detail in flags[code].get(index, flags[code].get(str(index), []))]

    def test_leaf_engines_against_oracle(self):
        """BR-EN-01/02/04/05/07 and BR-DS-01..06 against SQL written independently."""
        _payload, v, _f = self.compute()
        y0, y1 = D(2025, 1, 1), D(2025, 12, 31)
        rec, _c = self.oracle_sum(self.acc_receivable, y0, y1)
        self.assertAlmostEqual(v["REC"][0], rec, places=2)
        pay, _c = self.oracle_sum(self.acc_payable, y0, y1)
        self.assertAlmostEqual(v["PAYC"][0], pay if pay < 0 else 0.0, places=2)
        self.assertAlmostEqual(v["PAYD"][0], -pay if pay > 0 else 0.0, places=2)
        bank_all, _c = self.oracle_sum(self.acc_bank, None, y1)
        self.assertAlmostEqual(v["BANKALL"][0], bank_all, places=2)
        bank_open, _c = self.oracle_sum(self.acc_bank, None, D(2024, 12, 31))
        self.assertAlmostEqual(v["OPEN"][0], bank_open, places=2)
        fytd, _c = self.oracle_sum(self.acc_revenue, y0, y1)
        self.assertAlmostEqual(v["FYTD"][0], fytd, places=2)
        prev_fy, _c = self.oracle_sum(self.acc_revenue, None, D(2024, 12, 31))
        self.assertAlmostEqual(v["PREVFY"][0], prev_fy, places=2)
        prp, _c = self.oracle_sum(self.acc_revenue, D(2024, 1, 1), D(2024, 12, 31))
        self.assertAlmostEqual(v["PRP"][0], prp, places=2)  # full fiscal year -> previous same-length period
        cash_accounts = self.env["account.account"].search([("account_type", "=", "asset_cash"), ("company_ids", "in", self.company.id)])
        cash, _c = self.oracle_sum(cash_accounts, y0, y1)
        self.assertAlmostEqual(v["CASH"][0], cash, places=2)
        p0, _c = self.oracle_sum(None, y0, y1, extra=SQL("l.partner_id = %s", self.partner0.id))
        self.assertAlmostEqual(v["P0"][0], -p0, places=2)
        _t, count = self.oracle_sum(None, y0, y1, journal_ids=[self.journal_bank.id])
        self.assertEqual(v["CNT"][0], count)
        self.assertAlmostEqual(v["POS"][0], rec if rec < 0 else 0.0, places=2)
        self.assertAlmostEqual(v["TAG"][0], 300.0, places=2)  # credit 300 negated
        self.assertAlmostEqual(v["EXT"][0], 100.0, places=2)
        self.assertAlmostEqual(v["EXTR"][0], 21.0, places=2)  # most recent, rounding=0
        self.assertEqual(v["TXT"][0], "[21]")

    def test_aggregation_and_subformulas(self):
        """BR-EN-03 + every subformula pattern of the l10n inventory (`05` §3.1.4)."""
        _payload, v, f = self.compute()
        rec, cash = v["REC"][0], v["CASH"][0]
        self.assertAlmostEqual(v["AGG"][0], rec + 2 * cash - 50.0, places=2)
        self.assertEqual(v["DIV"][0], 0.0)
        self.assertIn("division_by_zero", self.flag_names(f, "DIV"))
        self.assertEqual(v["DIVI"][0], 0.0)
        self.assertFalse(self.flag_names(f, "DIVI"))
        self.assertIsNone(v["CYC1"][0])
        self.assertIn("circular_reference", self.flag_names(f, "CYC1"))
        self.assertIn("circular_reference", self.flag_names(f, "CYC2"))
        self.assertEqual(v["ABOVE"][0], 0.0)
        self.assertAlmostEqual(v["BELOW"][0], rec, places=2)
        self.assertAlmostEqual(v["OTHER"][0], cash, places=2)
        self.assertEqual(v["RND"][0] % 100, 0)
        self.assertLessEqual(abs(v["RND"][0]), abs(rec) + 1e-6)  # DOWN = towards zero
        self.assertIn("not_supported", self.flag_names(f, "BADCUR"))
        self.assertIn("not_supported", self.flag_names(f, "BADSUB"))
        self.assertIn("formula_error", self.flag_names(f, "UNKNOWN"))
        self.assertIn("not_supported", self.flag_names(f, "CUS"))
        self.assertIn("not_supported", self.flag_names(f, "REF"))
        pay_total, _c = self.oracle_sum(self.acc_payable, D(2025, 1, 1), D(2025, 12, 31))
        self.assertAlmostEqual(v["PARENT"][0], rec + pay_total, places=2)

    def test_groupby_lines(self):
        """F-EN-04: group-by partner children sum to the line."""
        payload, v, _f = self.compute()
        parent = next(l for l in payload["lines"] if l.get("code") == "GB")
        self.assertTrue(parent["foldable"])
        children = [l for l in payload["lines"] if l["parent"] == parent["id"]]
        self.assertTrue(children)
        self.assertAlmostEqual(sum(c["v"][0] for c in children), v["GB"][0], places=2)
        child = next(c for c in children if c["id"].endswith(f"partner_id:{self.partner0.id}"))
        expected, _c = self.oracle_sum(self.acc_receivable, D(2025, 1, 1), D(2025, 12, 31),
                                       extra=SQL("l.partner_id = %s", self.partner0.id))
        self.assertAlmostEqual(child["v"][0], expected, places=2)
        action = self.report.ledgerline_audit(self.year_options(2025), child["id"], "p0:balance")
        items = self.env["account.move.line"].search(action["domain"])
        self.assertAlmostEqual(sum(items.mapped("balance")), expected, places=2)

    def test_comparison_one_scan(self):
        """BR-CP-01, NFR-P-02: 12 comparison periods cost the same number of queries as 1."""
        self.compute()  # warm caches

        def run(options):
            before = self.env.cr.sql_log_count
            payload = self.report.ledgerline_get_report(self.year_options(2025, **options))
            return self.env.cr.sql_log_count - before, payload

        single, _p = run({})
        many, payload = run({"comparison": {"mode": "previous", "count": 12}})
        self.assertEqual(single, many)
        self.assertEqual(len(payload["column_groups"]), 13)
        p1_index = next(i for i, c in enumerate(payload["columns"]) if c["group_key"] == "p1")
        rec_line = next(l for l in payload["lines"] if l.get("code") == "REC")
        expected, _c = self.oracle_sum(self.acc_receivable, D(2024, 1, 1), D(2024, 12, 31))
        self.assertAlmostEqual(rec_line["v"][p1_index], expected, places=2)

    def test_cross_report(self):
        """BR-EN-03: cross_report, with and without force_date_scope."""
        _payload, v, _f = self.compute(self.cross)
        rec, _c = self.oracle_sum(self.acc_receivable, D(2025, 1, 1), D(2025, 12, 31))
        rec_all, _c = self.oracle_sum(self.acc_receivable, None, D(2025, 12, 31))
        self.assertAlmostEqual(v["X1"][0], rec * 10, places=2)
        self.assertAlmostEqual(v["X2"][0], rec_all, places=2)

    def test_integer_rounding(self):
        """BR-EN-11: integer_rounding rounds each expression before aggregation."""
        self.report.integer_rounding = "DOWN"
        _payload, v, _f = self.compute()
        self.assertEqual(v["REC"][0], int(v["REC"][0]))
        self.assertEqual(v["AGG"][0], v["REC"][0] + 2 * v["CASH"][0] - 50.0)

    def test_audit_account_codes_cell(self):
        """BR-AU-01: audit domain of an account_codes cell sums to the figure."""
        options = self.year_options(2025)
        payload = self.report.ledgerline_get_report(options)
        rec_line = next(l for l in payload["lines"] if l.get("code") == "REC")
        action = self.report.ledgerline_audit(options, rec_line["id"], "p0:balance")
        items = self.env["account.move.line"].search(action["domain"])
        self.assertAlmostEqual(sum(items.mapped("balance")), rec_line["v"][0], places=2)
