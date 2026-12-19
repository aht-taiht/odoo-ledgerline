# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, LedgersCommon


@tagged("post_install", "-at_install")
class TestPartnerLedgers(LedgersCommon):
    """S10 receivable and S21 payable: one group per partner, rows by counterpart pair, balance of the partner."""

    def moves(self, xmlid, code, year=2026):
        options = self.year_options(year)
        line, rows = self.rows(xmlid, options, code)
        payload = self.payload(xmlid, options)
        moves = sorted(
            (self.cell(payload, r, "date"), self.cell(payload, r, "counterpart"),
             self.cell(payload, r, "debit") or 0, self.cell(payload, r, "credit") or 0) for r in rows)
        return line, moves, rows

    def balance(self, xmlid, line):
        payload = self.payload(xmlid, self.year_options(2026))
        return line["v"][next(i for i, c in enumerate(payload["columns"]) if c["expression_label"] == "balance")]

    def test_reports_are_declared(self):
        for xmlid in ("vn_ledger_s10", "vn_ledger_s21"):
            report = self.ledger(xmlid)
            self.assertEqual(report.availability_condition, "coa", xmlid)
            self.assertIn(report.ledgerline_handler, self.env, xmlid)

    def test_receivable_of_a_customer(self):
        """Customer B owed 150 M at the start of 2026, was invoiced 330 M (300 + 30 tax) and paid 80 M."""
        line, moves, rows = self.moves("vn_ledger_s10", "customer b")
        self.assertEqual(line["group"]["initial"], 150 * M)
        self.assertEqual(moves, [
            ("2026-02-01", "33311", 30 * M, 0), ("2026-02-01", "511", 300 * M, 0), ("2026-02-15", "112", 0, 80 * M)])
        self.assertEqual(rows[-1]["rb"], 400 * M)
        self.assertEqual(self.balance("vn_ledger_s10", line), 400 * M)

    def test_customer_with_a_credit_balance(self):
        line, _moves, rows = self.moves("vn_ledger_s10", "customer c")
        self.assertEqual(line["group"]["initial"], 0)
        self.assertEqual(rows[-1]["rb"], -40 * M)

    def test_payable_is_a_credit_balance(self):
        """Supplier A: credit balance 150 M at the start, 120 M bought in 2026: 270 M owed, shown as -270 M (credit)."""
        line, moves, rows = self.moves("vn_ledger_s21", "supplier a")
        self.assertEqual(line["group"]["initial"], -150 * M)
        self.assertEqual(moves, [("2026-03-15", "156", 0, 120 * M)])
        self.assertEqual([r["rb"] for r in rows], [-270 * M])
        self.assertEqual(self.balance("vn_ledger_s21", line), -270 * M)

    def test_supplier_we_prepaid_has_a_debit_balance(self):
        line, _moves, rows = self.moves("vn_ledger_s21", "supplier d")
        self.assertEqual(rows[-1]["rb"], 30 * M)
        self.assertEqual(self.balance("vn_ledger_s21", line), 30 * M)

    def test_only_the_accounts_of_the_book(self):
        """S10 reads 131 only, S21 331 only: the employee of 334 and the customers are not in the payable book."""
        names = {line["name"] for line in self.payload("vn_ledger_s21", self.year_options(2026))["lines"]
                 if line.get("kind") == "partner"}
        self.assertEqual(names, {"Supplier A", "Supplier D"})

    def test_every_partner_is_the_sum_of_its_rows(self):
        for xmlid in ("vn_ledger_s10", "vn_ledger_s21"):
            options = self.year_options(2026)
            payload = self.payload(xmlid, options)
            for line in payload["lines"]:
                if line.get("kind") != "partner" or not line["group"]["count"]:
                    continue
                _line, rows = self.rows(xmlid, options, line["code"])
                net = sum((self.cell(payload, r, "debit") or 0) - (self.cell(payload, r, "credit") or 0) for r in rows)
                self.assertAlmostEqual(
                    line["group"]["initial"] + net, self.balance(xmlid, line), places=2, msg=f"{xmlid} {line['name']}")
