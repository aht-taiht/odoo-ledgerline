# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, TaxCommon


@tagged("post_install", "-at_install")
class TestVatListing(TaxCommon):
    """Bảng kê hoá đơn: invoices by VAT rate, sales then purchases, invoice date, credit notes netted."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env

        def tax(use, rate):
            return env["account.tax"].search([
                ("type_tax_use", "=", use), ("amount", "=", rate), ("amount_type", "=", "percent"),
                ("company_id", "=", cls.company.id)], limit=1)
        cls.partner_b.vat = "0101234567"
        cls.s1 = cls.init_invoice("out_invoice", cls.partner_b, "2026-05-10", True, amounts=[60 * M, 40 * M], taxes=tax("sale", 10))
        cls.s2 = cls.init_invoice("out_invoice", cls.partner_c, "2026-06-10", True, amounts=[50 * M], taxes=tax("sale", 8))
        cls.s3 = cls.init_invoice("out_refund", cls.partner_b, "2026-07-10", True, amounts=[20 * M], taxes=tax("sale", 10))
        cls.draft = cls.init_invoice("out_invoice", cls.partner_c, "2026-05-15", False, amounts=[5 * M], taxes=tax("sale", 10))
        cls.p1 = cls.init_invoice("in_invoice", cls.partner_a, "2026-05-20", True, amounts=[70 * M], taxes=tax("purchase", 10))
        cls.p2 = cls.init_invoice("in_invoice", cls.partner_a, "2026-06-20", True, amounts=[10 * M], taxes=tax("purchase", 5))

    def listing(self, **extra):
        options = self.year_options(2026, **extra)
        payload = self.payload("vn_tax_vat_listing", options)
        self.options = options
        return payload

    def figures(self, payload, code):
        index = {c["expression_label"]: i for i, c in enumerate(payload["columns"])}
        line = self.group(payload, code)
        return {key: line["v"][index[key]] for key in ("count", "base", "tax")}

    def test_report_is_declared(self):
        report = self.tax_report("vn_tax_vat_listing")
        self.assertEqual(report.availability_condition, "coa")
        self.assertIn(report.ledgerline_handler, self.env)

    def test_sales_by_rate(self):
        payload = self.listing()
        self.assertEqual(self.figures(payload, "sale:10"), {"count": 2, "base": 80 * M, "tax": 8 * M})   # 100 - 20 credit note
        self.assertEqual(self.figures(payload, "sale:8"), {"count": 1, "base": 50 * M, "tax": 4 * M})

    def test_purchases_by_rate(self):
        payload = self.listing()
        self.assertEqual(self.figures(payload, "purchase:10"), {"count": 1, "base": 70 * M, "tax": 7 * M})
        self.assertEqual(self.figures(payload, "purchase:5"), {"count": 1, "base": 10 * M, "tax": 0.5 * M})

    def test_section_totals(self):
        payload = self.listing()
        self.assertEqual(self.figures(payload, "sale"), {"count": 3, "base": 130 * M, "tax": 12 * M})
        self.assertEqual(self.figures(payload, "purchase"), {"count": 2, "base": 80 * M, "tax": 7.5 * M})

    def test_an_invoice_with_two_lines_is_one_invoice(self):
        """s1 has two lines at 10%: counted once, listed once, with the base of both."""
        payload = self.listing()
        line = self.group(payload, "sale:10")
        report = self.tax_report("vn_tax_vat_listing")
        page = report.ledgerline_get_page(self.options, line["id"], line["group"]["cursor_first"], "first", 50)
        index = {c["expression_label"]: i for i, c in enumerate(payload["columns"])}
        rows = [(r["v"][index["voucher"]], r["v"][index["partner"]], r["v"][index["vat"]], r["v"][index["base"]],
                 r["v"][index["tax"]]) for r in page["rows"]]
        self.assertEqual(rows, [
            (self.s1.name, "Customer B", "0101234567", 100 * M, 10 * M),
            (self.s3.name, "Customer B", "0101234567", -20 * M, -2 * M)])

    def test_draft_invoices_are_not_listed(self):
        payload = self.listing()
        self.assertEqual(self.figures(payload, "sale")["count"], 3)

    def test_the_invoice_date_decides_the_period(self):
        payload = self.payload("vn_tax_vat_listing", {"period": {"preset": "custom", "date_from": "2026-06-01", "date_to": "2026-06-30"}})
        self.assertEqual(self.figures(payload, "sale"), {"count": 1, "base": 50 * M, "tax": 4 * M})
        self.assertEqual(self.figures(payload, "purchase"), {"count": 1, "base": 10 * M, "tax": 0.5 * M})

    def test_prints_in_the_statutory_layout(self):
        from odoo.addons.ledgerline_reports.engine import export
        report = self.tax_report("vn_tax_vat_listing")
        source = export.ExportSource(report, self.year_options(2026), unfold_all=True)
        xml_id, data = source.handler._ledgerline_pdf_document(source, list(source.iter_rows()))
        self.assertEqual(data["form"]["title"], "LIST OF VAT INVOICES")
        html = self.env["ir.actions.report"]._render_qweb_html(self.env.ref(xml_id), [report.id], data=data)[0].decode()
        self.assertIn("LIST OF VAT INVOICES", html)

    # -- record rules of the reader (raw SQL must not bypass them) -----------------------
    def hide(self, model, domain):
        """A read restriction for everyone but the superuser (Odoo 20: ``ir.access`` without group = the old global
        record rule): what the reader is not allowed to see."""
        return self.env["ir.access"].create({
            "name": f"test: hide from readers ({model})", "model_id": self.env["ir.model"]._get_id(model),
            "operation": "r", "domain": domain})

    def read_as_accountant(self, report, options, login):
        reader = self.create_user(login, "account.group_account_readonly")
        self.company.ledgerline_cache_enabled = False
        return report.with_user(reader).ledgerline_get_report(options)

    def test_the_record_rules_of_the_journal_items_apply(self):
        """p2 (purchases at 5%) hidden from readers by a rule on its journal items: not listed for the accountant."""
        self.hide("account.move.line", f"[('move_id', '!=', {self.p2.id})]")
        payload = self.read_as_accountant(self.tax_report("vn_tax_vat_listing"), self.year_options(2026), "vn_vat_rule_aml")
        self.assertNotIn("purchase:5", [line.get("code") for line in payload["lines"]])
        self.assertEqual(self.figures(payload, "purchase"), {"count": 1, "base": 70 * M, "tax": 7 * M})

    def test_the_record_rules_of_the_invoices_apply(self):
        """s2 (sales at 8%) hidden from readers by a rule on the invoices: not listed for the accountant."""
        self.hide("account.move", f"[('id', '!=', {self.s2.id})]")
        payload = self.read_as_accountant(self.tax_report("vn_tax_vat_listing"), self.year_options(2026), "vn_vat_rule_move")
        self.assertNotIn("sale:8", [line.get("code") for line in payload["lines"]])
        self.assertEqual(self.figures(payload, "sale"), {"count": 2, "base": 80 * M, "tax": 8 * M})
