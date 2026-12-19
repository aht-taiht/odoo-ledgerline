# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, LedgersCommon


@tagged("post_install", "-at_install")
class TestGeneralJournal(LedgersCommon):
    """S03a: every journal item of the period in order of posting, with its account and counterpart accounts."""

    def test_report_is_declared(self):
        report = self.ledger("vn_ledger_s03a")
        self.assertEqual(report.availability_condition, "coa")
        self.assertIn(report.ledgerline_handler, self.env)

    def test_one_book_whose_debit_equals_credit(self):
        options = self.year_options(2026)
        payload = self.payload("vn_ledger_s03a", options)
        groups = [line for line in payload["lines"] if line.get("kind") == "company"]
        self.assertEqual(len(groups), 1)
        index = {c["expression_label"]: i for i, c in enumerate(payload["columns"])}
        self.assertEqual(groups[0]["group"]["count"], 23)
        self.assertEqual(groups[0]["v"][index["debit"]], 887 * M)
        self.assertEqual(groups[0]["v"][index["credit"]], 887 * M)
        self.assertEqual(groups[0]["v"][index["balance"]], 0)

    def test_rows_carry_account_and_counterpart(self):
        options = self.year_options(2026)
        _line, rows = self.rows("vn_ledger_s03a", options, self.company.name.lower())
        payload = self.payload("vn_ledger_s03a", options)
        self.assertEqual(len(rows), 23)
        first = rows[0]
        self.assertEqual(self.cell(payload, first, "date"), "2026-02-01")
        self.assertEqual(self.cell(payload, first, "account"), "1311")
        self.assertEqual(self.cell(payload, first, "counterpart"), "33311;511")
        self.assertEqual(self.cell(payload, first, "debit"), 330 * M)
        dates = [self.cell(payload, r, "date") for r in rows]
        self.assertEqual(dates, sorted(dates))


@tagged("post_install", "-at_install")
class TestInvoiceRegisters(LedgersCommon):
    """S07 sales and S08 purchase registers: one row per invoice or credit note, signed amounts, grouped by journal."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tax_sale = cls.env["account.tax"].search([("type_tax_use", "=", "sale"), ("company_id", "=", cls.company.id)], limit=1)
        tax_purchase = cls.env["account.tax"].search(
            [("type_tax_use", "=", "purchase"), ("company_id", "=", cls.company.id)], limit=1)
        cls.partner_b.vat = "0101234567"
        cls.sale1 = cls.init_invoice("out_invoice", cls.partner_b, "2026-05-10", True, amounts=[100 * M], taxes=tax_sale)
        cls.sale2 = cls.init_invoice("out_invoice", cls.partner_c, "2026-06-10", True, amounts=[50 * M], taxes=tax_sale)
        cls.refund = cls.init_invoice("out_refund", cls.partner_b, "2026-07-10", True, amounts=[20 * M], taxes=tax_sale)
        cls.draft = cls.init_invoice("out_invoice", cls.partner_c, "2026-08-10", False, amounts=[5 * M], taxes=tax_sale)
        cls.bill = cls.init_invoice("in_invoice", cls.partner_a, "2026-05-20", True, amounts=[70 * M], taxes=tax_purchase)
        cls.bill_refund = cls.init_invoice("in_refund", cls.partner_a, "2026-06-20", True, amounts=[10 * M], taxes=tax_purchase)

    def register(self, xmlid, **extra):
        options = self.year_options(2026, **extra)
        payload = self.payload(xmlid, options)
        groups = [line for line in payload["lines"] if line.get("kind") == "journal"]
        rows = []
        for group in groups:
            rows += self.rows(xmlid, options, group["code"])[1]
        return payload, groups, rows

    def test_reports_are_declared(self):
        for xmlid in ("vn_ledger_s07", "vn_ledger_s08"):
            self.assertIn(self.ledger(xmlid).ledgerline_handler, self.env, xmlid)

    def test_sales_register_lists_posted_invoices_and_credit_notes(self):
        payload, _groups, rows = self.register("vn_ledger_s07")
        self.assertEqual(len(rows), 3)                       # the draft invoice is not there
        by_voucher = {self.cell(payload, r, "voucher"): r for r in rows}
        for move in (self.sale1, self.sale2, self.refund):
            row = by_voucher[move.name]
            self.assertEqual(self.cell(payload, row, "date"), str(move.date))
            self.assertEqual(self.cell(payload, row, "total"), move.amount_total_signed, move.name)
            self.assertEqual(self.cell(payload, row, "tax"), move.amount_tax_signed, move.name)
            self.assertEqual(self.cell(payload, row, "untaxed"), move.amount_untaxed_signed, move.name)
        self.assertEqual(self.cell(payload, by_voucher[self.sale1.name], "partner"), "Customer B")
        self.assertEqual(self.cell(payload, by_voucher[self.sale1.name], "vat"), "0101234567")

    def test_credit_note_is_negative_and_totals_add_up(self):
        payload, groups, rows = self.register("vn_ledger_s07")
        refund = next(r for r in rows if self.cell(payload, r, "voucher") == self.refund.name)
        self.assertLess(self.cell(payload, refund, "total"), 0)
        index = {c["expression_label"]: i for i, c in enumerate(payload["columns"])}
        for key, field in (("total", "amount_total_signed"), ("tax", "amount_tax_signed"),
                           ("untaxed", "amount_untaxed_signed")):
            expected = sum(m[field] for m in (self.sale1, self.sale2, self.refund))
            self.assertEqual(sum(g["v"][index[key]] for g in groups), expected, key)
        self.assertEqual(sum(g["group"]["count"] for g in groups), 3)

    def test_draft_invoices_on_request(self):
        _payload, _groups, rows = self.register("vn_ledger_s07", include_draft=True)
        self.assertEqual(len(rows), 4)

    def test_purchase_register(self):
        payload, _groups, rows = self.register("vn_ledger_s08")
        by_voucher = {self.cell(payload, r, "voucher"): r for r in rows}
        self.assertEqual(set(by_voucher), {self.bill.name, self.bill_refund.name})
        self.assertEqual(self.cell(payload, by_voucher[self.bill.name], "total"), self.bill.amount_total_signed)
        self.assertEqual(self.cell(payload, by_voucher[self.bill_refund.name], "untaxed"),
                         self.bill_refund.amount_untaxed_signed)


@tagged("post_install", "-at_install")
class TestSpecialJournals(LedgersCommon):
    """S03a1-S03a4: one row per entry whose anchor account is cash/bank or receivable/payable; the counterpart amounts in
    one column per account group."""

    def book(self, xmlid):
        options = self.year_options(2026)
        payload = self.payload(xmlid, options)
        groups = [line for line in payload["lines"] if line.get("kind") == "company"]
        rows = self.rows(xmlid, options, groups[0]["code"])[1] if groups else []
        return payload, groups, rows

    def amounts(self, payload, row):
        keys = [c["expression_label"] for c in payload["columns"] if c["figure_type"] == "monetary"]
        return {key: self.cell(payload, row, key) or 0 for key in keys}

    def receipts_for_accountant(self, login):
        payload = self.read_as_accountant(self.ledger("vn_ledger_s03a1"), self.year_options(2026), login)
        index = {c["expression_label"]: i for i, c in enumerate(payload["columns"])}
        group = next(line for line in payload["lines"] if line.get("kind") == "company")
        return {key: group["v"][index[key]] for key in ("money", "ar", "rev")}, group["group"]["count"]

    def test_the_record_rules_of_the_entries_apply(self):
        """The receipt of 15/02 (80) hidden from readers by a rule on the entries: the book of the accountant is 42."""
        receipt = self.env["account.move"].search([("company_id", "=", self.company.id), ("date", "=", "2026-02-15")])
        self.assertEqual(len(receipt), 1)
        self.hide("account.move", f"[('id', '!=', {receipt.id})]")
        self.assertEqual(self.receipts_for_accountant("vn_s03a_rule_move"), ({"money": 42 * M, "ar": 40 * M, "rev": 2 * M}, 2))

    def test_the_record_rules_of_the_journal_items_apply(self):
        """The other income of 01/07 (Cr 711, 2) hidden from readers by a rule on its journal item: not in the book."""
        income = self.account("711")
        self.hide("account.move.line", f"[('account_id', '!=', {income.id})]")
        self.assertEqual(self.receipts_for_accountant("vn_s03a_rule_aml"), ({"money": 120 * M, "ar": 120 * M, "rev": 0}, 2))

    def test_reports_are_declared(self):
        for xmlid in ("vn_ledger_s03a1", "vn_ledger_s03a2", "vn_ledger_s03a3", "vn_ledger_s03a4"):
            self.assertIn(self.ledger(xmlid).ledgerline_handler, self.env, xmlid)

    def test_cash_receipts(self):
        """Dr 112 80 / Cr 1311, Dr 112 40 / Cr 1311, Dr 111 2 / Cr 711."""
        payload, groups, rows = self.book("vn_ledger_s03a1")
        by_date = {self.cell(payload, r, "date"): self.amounts(payload, r) for r in rows}
        self.assertEqual(by_date["2026-02-15"], {"money": 80 * M, "ar": 80 * M, "rev": 0, "ap": 0, "exp": 0, "tax": 0, "other": 0})
        self.assertEqual(by_date["2026-03-01"]["ar"], 40 * M)
        self.assertEqual(by_date["2026-07-01"]["rev"], 2 * M)
        index = {c["expression_label"]: i for i, c in enumerate(payload["columns"])}
        self.assertEqual(groups[0]["v"][index["money"]], 122 * M)
        self.assertEqual(groups[0]["v"][index["ar"]], 120 * M)
        self.assertEqual(groups[0]["group"]["count"], 3)

    def test_cash_disbursements(self):
        """Dr 3311 30, Dr 334 20, Dr 635 5, Dr 211 60, all against Cr 112: payables, expenses and the rest as other."""
        payload, groups, rows = self.book("vn_ledger_s03a2")
        by_date = {self.cell(payload, r, "date"): self.amounts(payload, r) for r in rows}
        self.assertEqual(by_date["2026-03-20"]["ap"], 30 * M)
        self.assertEqual(by_date["2026-04-10"]["other"], 20 * M)
        self.assertEqual(by_date["2026-05-01"]["exp"], 5 * M)
        self.assertEqual(by_date["2026-06-01"]["other"], 60 * M)
        index = {c["expression_label"]: i for i, c in enumerate(payload["columns"])}
        self.assertEqual(groups[0]["v"][index["money"]], 115 * M)
        self.assertEqual(groups[0]["v"][index["other"]], 80 * M)

    def test_purchases_journal(self):
        payload, groups, rows = self.book("vn_ledger_s03a3")
        self.assertEqual(len(rows), 1)
        amounts = self.amounts(payload, rows[0])
        self.assertEqual(self.cell(payload, rows[0], "date"), "2026-03-15")
        self.assertEqual(amounts["money"], 120 * M)
        self.assertEqual(amounts["inv"], 120 * M)

    def test_sales_journal_splits_revenue_and_tax(self):
        """Dr 1311 330 / Cr 511 300 + Cr 33311 30 is one row with 300 in revenue and 30 in tax."""
        payload, _groups, rows = self.book("vn_ledger_s03a4")
        self.assertEqual(len(rows), 1)
        amounts = self.amounts(payload, rows[0])
        self.assertEqual((amounts["money"], amounts["rev"], amounts["tax"], amounts["other"]),
                         (330 * M, 300 * M, 30 * M, 0))

    def test_a_row_is_the_sum_of_its_columns(self):
        for xmlid in ("vn_ledger_s03a1", "vn_ledger_s03a2", "vn_ledger_s03a3", "vn_ledger_s03a4"):
            payload, _groups, rows = self.book(xmlid)
            for row in rows:
                amounts = self.amounts(payload, row)
                self.assertAlmostEqual(amounts["money"], sum(v for k, v in amounts.items() if k != "money"), places=2,
                                       msg=xmlid)
