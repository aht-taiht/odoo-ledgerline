# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import SQL

from .common import LedgerlineCommon

D = datetime.date
PL_TYPES = ("income", "income_other", "expense", "expense_other", "expense_depreciation", "expense_direct_cost")


@tagged("post_install", "-at_install")
class TestReportCatalog(LedgerlineCommon):
    """BR-BS/PL/PT/AG/CF/TX/JR/BRR on the seeded ledger, checked against SQL."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.ledgerline_cache_enabled = False
        # BR-AG-02: invoice 1,000 on March 1st, payment 400 on April 15th
        cls.customer = cls.env["res.partner"].create({"name": "LL Aged Customer"})
        cls.invoice = cls.init_invoice("out_invoice", partner=cls.customer, invoice_date="2026-03-01",
                                       amounts=[1000.0], post=True)
        cls.invoice_taxed = cls.init_invoice("out_invoice", partner=cls.customer, invoice_date="2026-02-10",
                                             amounts=[500.0], taxes=cls.tax_sale_a, post=True)
        cls.bill_taxed = cls.init_invoice("in_invoice", partner=cls.partners[1], invoice_date="2026-02-11",
                                          amounts=[300.0], taxes=cls.tax_purchase_a, post=True)
        payment = cls.env["account.move"].create({
            "journal_id": cls.journal_bank.id,
            "date": "2026-04-15",
            "line_ids": [
                Command.create({"account_id": cls.acc_bank.id, "debit": 400.0, "partner_id": cls.customer.id}),
                Command.create({"account_id": cls.acc_receivable.id, "credit": 400.0, "partner_id": cls.customer.id}),
            ],
        })
        payment.action_post()
        inv_line = cls.invoice.line_ids.filtered(lambda l: l.account_id == cls.acc_receivable)
        pay_line = payment.line_ids.filtered(lambda l: l.account_id == cls.acc_receivable)
        (inv_line + pay_line).reconcile()

    def by_code(self, payload):
        return {line.get("code"): line for line in payload["lines"] if line.get("code")}

    def accounts_of(self, types):
        return self.env["account.account"].search([("company_ids", "in", self.company.id), ("account_type", "in", list(types))])

    # ------------------------------------------------------------------ #
    def test_balance_sheet(self):
        """BR-BS-01..04: lines vs SQL, Assets = Liabilities + Equity, no warning."""
        bs = self.env.ref("ledgerline_reports.report_balance_sheet")
        payload = bs.ledgerline_get_report({"period": {"preset": "custom", "date_to": "2026-06-30"},
                                            "comparison": {"mode": "previous", "count": 1}})
        self.assertEqual(payload["options"]["period"]["mode"], "single")
        lines = self.by_code(payload)
        end = D(2026, 6, 30)
        rec, _c = self.oracle_sum(self.accounts_of(["asset_receivable"]), None, end)
        self.assertAlmostEqual(lines["REC"]["v"][0], rec, places=2)
        pay, _c = self.oracle_sum(self.accounts_of(["liability_payable"]), None, end)
        self.assertAlmostEqual(lines["PAY"]["v"][0], -pay, places=2)
        cye, _c = self.oracle_sum(self.accounts_of(PL_TYPES), D(2026, 1, 1), end)
        self.assertAlmostEqual(lines["CYE"]["v"][0], -cye, places=2)
        prev_pl, _c = self.oracle_sum(self.accounts_of(PL_TYPES), None, D(2025, 12, 31))
        unaffected, _c = self.oracle_sum(self.accounts_of(["equity_unaffected"]), None, end)
        self.assertAlmostEqual(lines["PYE"]["v"][0], -prev_pl - unaffected, places=2)
        for index in range(2):
            self.assertAlmostEqual(lines["TA"]["v"][index], lines["LE"]["v"][index], places=2)
        self.assertFalse([w for w in payload["warnings"] if w["type"] == "unbalanced"])
        # previous period column = end of previous fiscal year for a single-date report
        self.assertEqual(payload["column_groups"][1]["date_to"], "2025-12-31")
        groups = [l for l in payload["lines"] if l["parent"] == lines["REC"]["id"]]
        self.assertAlmostEqual(sum(g["v"][0] for g in groups), lines["REC"]["v"][0], places=2)

    def test_profit_loss_and_explain(self):
        """BR-PL-01 and S-02: Net Profit = -Σ income/expense; explanation terms add up."""
        pl = self.env.ref("ledgerline_reports.report_profit_loss")
        options = self.year_options(2025)
        payload = pl.ledgerline_get_report(options)
        lines = self.by_code(payload)
        total, _c = self.oracle_sum(self.accounts_of(PL_TYPES), D(2025, 1, 1), D(2025, 12, 31))
        self.assertAlmostEqual(lines["NEP"]["v"][0], -total, places=2)
        revenue, _c = self.oracle_sum(self.accounts_of(["income"]), D(2025, 1, 1), D(2025, 12, 31))
        self.assertAlmostEqual(lines["REV"]["v"][0], -revenue, places=2)
        explanation = pl.ledgerline_explain(options, lines["NEP"]["id"], "p0:balance")
        signed = sum((-t["value"] if t["op"] == "-" else t["value"]) for t in explanation["terms"])
        self.assertAlmostEqual(signed, explanation["total"], places=2)
        self.assertTrue(lines["NEP"]["explain"])

    def test_partner_ledger(self):
        """BR-PT-01..03: per partner opening (before the period) and movements, Unknown Partner."""
        report = self.env.ref("ledgerline_reports.report_partner_ledger")
        options = self.year_options(2026)
        payload = report.ledgerline_get_report(options)
        accounts = self.accounts_of(["asset_receivable", "liability_payable"])
        for partner in (self.customer, self.partners[0]):
            line = self.line_by_id(payload, f"H:pl/partner_id:{partner.id}")
            extra = SQL("l.partner_id = %s", partner.id)
            initial, _c = self.oracle_sum(accounts, None, D(2025, 12, 31), extra=extra)
            period, count = self.oracle_sum(accounts, D(2026, 1, 1), D(2026, 12, 31), extra=extra)
            self.assertAlmostEqual(line["group"]["initial"], initial, places=2)
            self.assertEqual(line["group"]["count"], count)
            self.assertAlmostEqual(line["v"][self.column_index(payload, "p0:balance")], initial + period, places=2)
        receivable_only = report.ledgerline_get_report(self.year_options(2026, account_type="receivable"))
        payable_partner = f"H:pl/partner_id:{self.partners[1].id}"
        rec_lines = {l["id"]: l for l in receivable_only["lines"]}
        if payable_partner in rec_lines:
            extra = SQL("l.partner_id = %s", self.partners[1].id)
            rec, count = self.oracle_sum(self.accounts_of(["asset_receivable"]), D(2026, 1, 1), D(2026, 12, 31), extra=extra)
            self.assertEqual(rec_lines[payable_partner]["group"]["count"], count)
        line = self.line_by_id(payload, f"H:pl/partner_id:{self.customer.id}")
        page = report.ledgerline_get_page(options, line["id"], line["group"]["cursor_first"], "first", 20)
        self.assertTrue(page["rows"])
        self.assertAlmostEqual(page["rows"][-1]["rb"], line["v"][self.column_index(payload, "p0:balance")], places=2)

    def test_aged_receivable_at_date(self):
        """BR-AG-01/02: invoice 1,000 (Mar 1), paid 400 (Apr 15) -> 1,000 open on Mar 31, 600 on Apr 30."""
        report = self.env.ref("ledgerline_reports.report_aged_receivable")
        line_id = f"H:ag/partner_id:{self.customer.id}"
        march = report.ledgerline_get_report({"period": {"preset": "custom", "date_to": "2026-03-31"}})
        april = report.ledgerline_get_report({"period": {"preset": "custom", "date_to": "2026-04-30"}})
        total_m = self.line_by_id(march, line_id)["v"][self.column_index(march, "p0:total")]
        total_a = self.line_by_id(april, line_id)["v"][self.column_index(april, "p0:total")]
        taxed = self.invoice_taxed.amount_total
        self.assertAlmostEqual(total_m, 1000.0 + taxed, places=2)
        self.assertAlmostEqual(total_a, 600.0 + taxed, places=2)
        # buckets: the March invoice is due on March 1st (immediate) -> 1-30 days at March 31
        self.assertAlmostEqual(self.line_by_id(march, line_id)["v"][self.column_index(march, "p0:period1")],
                               1000.0, places=2)
        line = self.line_by_id(april, line_id)
        page = report.ledgerline_get_page({"period": {"preset": "custom", "date_to": "2026-04-30"}},
                                          line_id, line["group"]["cursor_first"], "first", 20)
        self.assertAlmostEqual(sum(r["v"][-1] for r in page["rows"]), total_a, places=2)
        # option: 15-day periods move the invoice to the 31-45 bucket on April 30 (age 60 -> period 4)
        april15 = report.ledgerline_get_report({"period": {"preset": "custom", "date_to": "2026-04-30"},
                                                "extra": {"aging_interval": 15}})
        self.assertEqual(april15["options"]["extra"]["aging_interval"], 15)
        self.assertAlmostEqual(self.line_by_id(april15, line_id)["v"][self.column_index(april15, "p0:period4")],
                               600.0, places=2)
        # audit domain = exactly the documents open at the date (BR-AU-01)
        march_opts = {"period": {"preset": "custom", "date_to": "2026-03-31"}}
        action = report.ledgerline_audit(march_opts, line_id, "p0:total")
        items = self.env["account.move.line"].search(action["domain"])
        self.assertEqual(set(items.ids), {l.id for l in (self.invoice | self.invoice_taxed).line_ids
                                          if l.account_id == self.acc_receivable})
        bucket = report.ledgerline_audit(march_opts, line_id, "p0:period1")
        self.assertEqual(self.env["account.move.line"].search(bucket["domain"]).move_id, self.invoice)

    def test_aged_payable_sign(self):
        report = self.env.ref("ledgerline_reports.report_aged_payable")
        payload = report.ledgerline_get_report({"period": {"preset": "custom", "date_to": "2026-12-31"}})
        line = self.line_by_id(payload, f"H:ap/partner_id:{self.partners[1].id}")
        self.assertGreater(line["v"][self.column_index(payload, "p0:total")], 0)

    def test_generic_tax_report(self):
        """BR-TX-01: Net = base lines, Tax = tax lines; sales shown positive."""
        report = self.env.ref("account.generic_tax_report")
        payload = report.ledgerline_get_report({"period": {"preset": "custom", "date_from": "2026-02-01",
                                                           "date_to": "2026-02-28"}, "variant_id": report.id})
        tax_line = self.line_by_id(payload, f"H:tx/sale/tax:{self.tax_sale_a.id}")
        self.assertAlmostEqual(tax_line["v"][0], 500.0, places=2)
        self.assertAlmostEqual(tax_line["v"][1], self.invoice_taxed.amount_tax, places=2)
        purchase = self.line_by_id(payload, f"H:tx/purchase/tax:{self.tax_purchase_a.id}")
        self.assertAlmostEqual(purchase["v"][0], 300.0, places=2)
        action = report.ledgerline_audit({"period": {"preset": "custom", "date_from": "2026-02-01",
                                                     "date_to": "2026-02-28"}, "variant_id": report.id},
                                         tax_line["id"], "p0:tax")
        items = self.env["account.move.line"].search(action["domain"])
        self.assertAlmostEqual(-sum(items.mapped("balance")), tax_line["v"][1], places=2)
        for variant in ("account.generic_tax_report_account_tax", "account.generic_tax_report_tax_account"):
            v = self.env.ref(variant)
            vp = v.ledgerline_get_report({"period": {"preset": "custom", "date_from": "2026-02-01",
                                                     "date_to": "2026-02-28"}, "variant_id": v.id})
            top = [l for l in vp["lines"] if not l["parent"]]
            self.assertTrue(top)

    def test_generic_tax_report_with_a_group_tax(self):
        """F-16: a sales group tax with children of use 'none' is listed with its children, sales positive."""
        report = self.env.ref("account.generic_tax_report")
        children = self.env["account.tax"].create([
            {"name": "LL child 5%", "amount": 5.0, "amount_type": "percent", "type_tax_use": "none"},
            {"name": "LL child 3%", "amount": 3.0, "amount_type": "percent", "type_tax_use": "none"}])
        group = self.env["account.tax"].create({
            "name": "LL group 8%", "amount_type": "group", "type_tax_use": "sale",
            "children_tax_ids": [Command.set(children.ids)]})
        invoice = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.partner_a.id, "invoice_date": "2026-03-10",
            "invoice_line_ids": [Command.create({
                "name": "x", "quantity": 1, "price_unit": 100.0, "tax_ids": [Command.set(group.ids)]})]})
        invoice.action_post()
        payload = report.ledgerline_get_report({"period": {"preset": "custom", "date_from": "2026-03-01",
                                                           "date_to": "2026-03-31"}, "variant_id": report.id})
        group_id = f"H:tx/sale/tax:{group.id}"
        self.assertAlmostEqual(self.line_by_id(payload, group_id)["v"][1], 8.0, places=2)
        for child, amount in zip(children, (5.0, 3.0), strict=True):
            self.assertAlmostEqual(self.line_by_id(payload, f"{group_id}/tax:{child.id}")["v"][1], amount, places=2)

    def test_header_names_the_computed_report(self):
        """The title names the report whose figures are displayed (the selected variant)."""
        root = self.env.ref("account.generic_tax_report")
        variant = self.env.ref("account.generic_tax_report_tax_account")
        period = {"preset": "custom", "date_from": "2026-02-01", "date_to": "2026-02-28"}
        payload = root.ledgerline_get_report(dict(period, variant_id=variant.id))
        self.assertEqual(payload["report"]["id"], variant.id)
        self.assertEqual(payload["report"]["name"], variant.name)
        # the variant opened on its own keeps its own name
        own = variant.ledgerline_get_report(dict(period, variant_id=variant.id))
        self.assertEqual(own["report"]["name"], variant.name)
        # without a variant the title names the report that is computed (the country
        # variant of BR-TX-03 when the company has one)
        plain = root.ledgerline_get_report(dict(period))
        computed = self.env["account.report"].browse(plain["report"]["id"])
        self.assertEqual(plain["report"]["name"], computed.name)

    def test_cash_flow(self):
        """BR-CF-01..05: beginning + movements = end; counterpart flows = -balance."""
        report = self.env.ref("ledgerline_reports.report_cash_flow")
        payload = report.ledgerline_get_report(self.year_options(2025))
        begin = self.line_by_id(payload, "H:cf/begin")["v"][0]
        end = self.line_by_id(payload, "H:cf/end")["v"][0]
        cash = self.accounts_of(["asset_cash"])
        expected_begin, _c = self.oracle_sum(cash, None, D(2024, 12, 31))
        expected_end, _c = self.oracle_sum(cash, None, D(2025, 12, 31))
        self.assertAlmostEqual(begin, expected_begin, places=2)
        self.assertAlmostEqual(end, expected_end, places=2)
        sections = sum(l["v"][0] for l in payload["lines"] if l["parent"] is None and l["id"] not in ("H:cf/begin", "H:cf/end"))
        self.assertAlmostEqual(begin + sections, end, places=2)
        self.assertFalse([w for w in payload["warnings"] if w["type"] == "cash_control"])
        # every section can be traced: its journal items add up to minus the figure
        for line in payload["lines"]:
            if line["parent"] is None and line["id"] not in ("H:cf/begin", "H:cf/end"):
                action = report.ledgerline_audit(self.year_options(2025), line["id"], "p0:balance")
                items = self.env["account.move.line"].search(action["domain"])
                self.assertAlmostEqual(-sum(items.mapped("balance")), line["v"][0], places=2)

    def test_journal_report(self):
        """BR-JR-01/02: totals per journal; tax summary per journal."""
        report = self.env.ref("ledgerline_reports.report_journal")
        options = {"period": {"preset": "custom", "date_from": "2026-02-01", "date_to": "2026-02-28"}}
        payload = report.ledgerline_get_report(options)
        sale_journal = self.invoice_taxed.journal_id
        line = self.line_by_id(payload, f"H:jr/journal_id:{sale_journal.id}")
        debit, count = self.oracle_sum(None, D(2026, 2, 1), D(2026, 2, 28), field="debit", journal_ids=[sale_journal.id])
        self.assertAlmostEqual(line["v"][self.column_index(payload, "p0:debit")], debit, places=2)
        self.assertEqual(line["group"]["count"], count)
        summary = [l for l in payload["lines"] if l["parent"] == line["id"]]
        self.assertTrue(summary)
        self.assertAlmostEqual(summary[0]["v"][-1], -self.invoice_taxed.amount_tax, places=2)

    def test_bank_reconciliation_report(self):
        """BR-BRR-01/02: GL balance of the bank account and the difference formula."""
        report = self.env.ref("ledgerline_reports.report_bank_reconciliation")
        payload = report.ledgerline_get_report({"period": {"preset": "custom", "date_to": "2026-12-31"},
                                                "extra": {"bank_journal_id": self.journal_bank.id}})
        values = {l["id"].split("/")[-1]: l["v"][1] for l in payload["lines"]}
        gl, _c = self.oracle_sum(self.journal_bank.default_account_id, None, D(2026, 12, 31))
        self.assertAlmostEqual(values["gl"], gl, places=2)
        self.assertAlmostEqual(values["difference"],
                               values["gl"] - values["statement"] - values["no_statement"] - values["other"], places=2)

    def test_bank_reconciliation_in_a_foreign_currency_journal(self):
        """F-17: statements and transactions are in the currency of the journal; the book side must be too, or the
        difference is off by the exchange rate."""
        eur = self.setup_other_currency("EUR", rates=[("1900-01-01", 2.0)])  # 2 EUR for 1 unit of company currency
        journal = self.env["account.journal"].create({
            "name": "LL EUR bank", "type": "bank", "code": "LLEUR", "currency_id": eur.id,
            "company_id": self.company.id})
        self.env["account.bank.statement.line"].create({
            "journal_id": journal.id, "amount": 100.0, "date": "2026-03-01", "payment_ref": "EUR receipt"})
        report = self.env.ref("ledgerline_reports.report_bank_reconciliation")
        payload = report.ledgerline_get_report({"period": {"preset": "custom", "date_to": "2026-12-31"},
                                                "extra": {"bank_journal_id": journal.id}})
        values = {l["id"].split("/")[-1]: l["v"][1] for l in payload["lines"]}
        self.assertAlmostEqual(values["gl"], 100.0, places=2)
        self.assertAlmostEqual(values["no_statement"], 100.0, places=2)
        self.assertAlmostEqual(values["difference"], 0.0, places=2)

    def test_detail_sort_by_amount(self):
        """BR-PG-07: sort by amount with keyset (balance, id); running balance hidden."""
        gl = self.env.ref("ledgerline_reports.report_general_ledger")
        options = self.year_options(2025)
        payload = gl.ledgerline_get_report(options)
        line = self.line_by_id(payload, f"H:gl/account_id:{self.acc_bank.id}")
        balances = []
        page = gl.ledgerline_get_page(options, line["id"], None, "first", 20, None, "balance_desc")
        while True:
            balances += [(r["v"][4] or 0) - (r["v"][5] or 0) for r in page["rows"]]
            self.assertTrue(all(r["rb"] is None for r in page["rows"]))
            if not page["has_next"]:
                break
            page = gl.ledgerline_get_page(options, line["id"], page["cursor_next"], "next", 20, None, "balance_desc")
        self.assertEqual(balances, sorted(balances, reverse=True))
        self.assertEqual(len(balances), line["group"]["count"])
        with self.assertRaises(UserError):
            gl.ledgerline_get_page(options, line["id"], page["cursor_next"] or page["cursor_prev"], "next", 20, None, "date")

    def test_line_actions(self):
        gl = self.env.ref("ledgerline_reports.report_general_ledger")
        options = self.year_options(2025)
        payload = gl.ledgerline_get_report(options)
        line = self.line_by_id(payload, f"H:gl/account_id:{self.acc_bank.id}")
        self.assertEqual([a["key"] for a in line["actions"]], ["journal_items"])
        action = gl.ledgerline_line_action(options, line["id"], "journal_items")
        self.assertEqual(action["res_model"], "account.move.line")
        with self.assertRaises(UserError):
            gl.ledgerline_line_action(options, line["id"], "unlink")


@tagged("post_install", "-at_install")
class TestExternalValues(LedgerlineCommon):
    """Q-BA-07: manual cells editable by accounting administrators."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.ledgerline_cache_enabled = False
        cls.report = cls.env["account.report"].create({
            "name": "LL manual",
            "filter_date_range": True,
            "column_ids": [Command.create({"name": "Balance", "expression_label": "balance"})],
            "line_ids": [
                Command.create({"name": "Manual sum", "code": "MS", "expression_ids": [Command.create(
                    {"label": "balance", "engine": "external", "formula": "sum", "subformula": "editable;rounding=0"})]}),
                Command.create({"name": "Manual recent", "code": "MR", "expression_ids": [Command.create(
                    {"label": "balance", "engine": "external", "formula": "most_recent", "subformula": "editable"})]}),
                Command.create({"name": "Read only", "code": "RO", "expression_ids": [Command.create(
                    {"label": "balance", "engine": "external", "formula": "sum"})]}),
            ],
        })
        cls.readonly_user = new_test_user(cls.env, login="ll_ro_ext", groups="account.group_account_readonly",
                                          company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)])

    def test_edit_cells(self):
        options = self.year_options(2026)
        payload = self.report.ledgerline_get_report(options)
        lines = {l["code"]: l for l in payload["lines"]}
        self.assertTrue(lines["MS"]["edit"])
        self.assertFalse(lines["RO"]["edit"])
        self.report.ledgerline_set_external_value(options, lines["MS"]["id"], "p0:balance", "120.6")
        self.report.ledgerline_set_external_value(options, lines["MS"]["id"], "p0:balance", "100")
        self.report.ledgerline_set_external_value(options, lines["MR"]["id"], "p0:balance", "7.5")
        self.report.ledgerline_set_external_value(options, lines["MR"]["id"], "p0:balance", "8")
        payload = self.report.ledgerline_get_report(options)
        lines = {l["code"]: l for l in payload["lines"]}
        self.assertEqual(lines["MS"]["v"][0], 100.0)
        self.assertEqual(lines["MR"]["v"][0], 8.0)
        with self.assertRaises(UserError):
            self.report.ledgerline_set_external_value(options, lines["RO"]["id"], "p0:balance", "1")
        with self.assertRaises(UserError):
            self.report.with_user(self.readonly_user).ledgerline_set_external_value(
                options, lines["MS"]["id"], "p0:balance", "5")
