# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo.tests import tagged

from .common import LedgerlineCommon

D = datetime.date


@tagged("post_install", "-at_install")
class TestTrialBalance(LedgerlineCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tb = cls.env.ref("ledgerline_reports.report_trial_balance")
        cls.company.ledgerline_cache_enabled = False

    def values_by_key(self, payload, line):
        return {col["key"]: value for col, value in zip(payload["columns"], line["v"])}

    def net(self, values, prefix):
        return values[f"{prefix}:{prefix}_debit"] - values[f"{prefix}:{prefix}_credit"]

    def test_accounts_match_oracle_and_balance(self):
        """BR-TB-01/04: opening, period and ending per account; Debit = Credit on every block."""
        payload = self.tb.ledgerline_get_report(self.year_options(2025))
        for account in self.accounts:
            values = self.values_by_key(payload, self.line_by_id(payload, f"H:tb/account_id:{account.id}"))
            carries = account.internal_group not in ("income", "expense")
            opening, _c = self.oracle_sum(account, None if carries else D(2025, 1, 1), D(2024, 12, 31))
            debit, _c = self.oracle_sum(account, D(2025, 1, 1), D(2025, 12, 31), field="debit")
            credit, _c = self.oracle_sum(account, D(2025, 1, 1), D(2025, 12, 31), field="credit")
            ending, _c = self.oracle_sum(account, None if carries else D(2025, 1, 1), D(2025, 12, 31))
            self.assertAlmostEqual(self.net(values, "opening"), opening, places=2, msg=account.code)
            self.assertAlmostEqual(values["p0:debit"], debit, places=2)
            self.assertAlmostEqual(values["p0:credit"], credit, places=2)
            self.assertAlmostEqual(self.net(values, "ending"), ending, places=2)
        total = self.values_by_key(payload, self.line_by_id(payload, "H:tb/total"))
        for debit_key, credit_key in (("opening:opening_debit", "opening:opening_credit"),
                                      ("p0:debit", "p0:credit"),
                                      ("ending:ending_debit", "ending:ending_credit")):
            self.assertAlmostEqual(total[debit_key], total[credit_key], places=2, msg=debit_key)

    def test_undistributed_profit(self):
        """BR-TB-04: previous years' income/expense shown on one line."""
        payload = self.tb.ledgerline_get_report(self.year_options(2026))
        line = self.line_by_id(payload, "H:tb/undistributed")
        values = self.values_by_key(payload, line)
        pl = self.acc_revenue + self.acc_expense + self.acc_unaffected
        expected, _c = self.oracle_sum(pl, None, D(2025, 12, 31))
        self.assertAlmostEqual(self.net(values, "opening"), expected, places=2)

    def test_comparison_columns_single_scan(self):
        """BR-TB-03, BR-CP-01: N comparison periods add columns, not queries."""
        self.tb.ledgerline_get_report(self.year_options(2025))  # warm the definition cache

        def count(options):
            before = self.env.cr.sql_log_count
            payload = self.tb.ledgerline_get_report(options)
            return self.env.cr.sql_log_count - before, payload

        one, _p = count(self.year_options(2026))
        three, payload = count(self.year_options(2026, comparison={"mode": "previous", "count": 2}))
        self.assertEqual(one, three)
        keys = [col["key"] for col in payload["columns"]]
        self.assertEqual(keys[:2], ["opening:opening_debit", "opening:opening_credit"])
        self.assertEqual(keys[-2:], ["ending:ending_debit", "ending:ending_credit"])
        # chronological order: 2024, 2025, 2026
        groups = [k.split(":")[0] for k in keys[2:-2:2]]
        self.assertEqual(groups, ["p2", "p1", "p0"])
        line = self.line_by_id(payload, f"H:tb/account_id:{self.acc_bank.id}")
        values = self.values_by_key(payload, line)
        debit_2024, _c = self.oracle_sum(self.acc_bank, D(2024, 1, 1), D(2024, 12, 31), field="debit")
        self.assertAlmostEqual(values["p2:debit"], debit_2024, places=2)
        opening, _c = self.oracle_sum(self.acc_bank, None, D(2023, 12, 31))
        self.assertAlmostEqual(self.net(values, "opening"), opening, places=2)

    def test_hierarchy(self):
        """BR-TB-02: prefix tree, parent = sum of children."""
        payload = self.tb.ledgerline_get_report(self.year_options(2025, hierarchy=True))
        self.assertTrue(payload["options"]["hierarchy"])
        groups = [l for l in payload["lines"] if l["kind"] == "group"]
        self.assertTrue(groups)
        children = {}
        for line in payload["lines"]:
            children.setdefault(line["parent"], []).append(line)
        for group in groups:
            sums = [sum(child["v"][i] for child in children[group["id"]]) for i in range(len(group["v"]))]
            for got, want in zip(group["v"], sums):
                self.assertAlmostEqual(got, want, places=2)

    def test_audit_opening(self):
        """BR-AU-01: the audit action of an opening cell lists the items behind it."""
        options = self.year_options(2025)
        payload = self.tb.ledgerline_get_report(options)
        line_id = f"H:tb/account_id:{self.acc_bank.id}"
        action = self.tb.ledgerline_audit(options, line_id, "opening:opening_debit")
        self.assertEqual(action["res_model"], "account.move.line")
        items = self.env["account.move.line"].search(action["domain"])
        values = self.values_by_key(payload, self.line_by_id(payload, line_id))
        self.assertAlmostEqual(sum(items.mapped("balance")), self.net(values, "opening"), places=2)
