# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.addons.ledgerline_reports.engine import export
from odoo.tests import tagged

from .common import TaxCommon

TITLES = {
    "vn_tax_cit_provisional": "PROVISIONAL CORPORATE INCOME TAX",
    "vn_tax_cit_final": "CORPORATE INCOME TAX FINALIZATION",
    "vn_tax_pit_summary": "PERSONAL INCOME TAX WITHHELD",
    "vn_tax_vat_listing": "LIST OF VAT INVOICES",
}


@tagged("post_install", "-at_install")
class TestTaxPrint(TaxCommon):
    def test_every_report_prints(self):
        self.company.write({"vat": "0312345678", "ledgerline_vn_chief_accountant": "Le Van Minh"})
        self.company.ledgerline_cache_enabled = False
        for xmlid, title in TITLES.items():
            report = self.tax_report(xmlid)
            source = export.ExportSource(report, self.year_options(2026), unfold_all=True)
            xml_id, data = source.handler._ledgerline_pdf_document(source, list(source.iter_rows()))
            self.assertEqual(data["form"]["title"], title, xmlid)
            html = self.env["ir.actions.report"]._render_qweb_html(self.env.ref(xml_id), [report.id], data=data)[0].decode()
            self.assertIn(title, html, xmlid)
            self.assertIn("0312345678", html, xmlid)

    def test_cit_figures_in_the_print(self):
        source = export.ExportSource(self.tax_report("vn_tax_cit_final"), self.year_options(2026))
        _xml_id, data = source.handler._ledgerline_pdf_document(source, list(source.iter_rows()))
        cells = {cell for row in data["rows"] for cell in row["cells"]}
        self.assertIn("97.000.000", cells)
        self.assertIn("15,0%", cells)

    def test_vietnamese_names(self):
        self.env["res.lang"]._activate_lang("vi_VN")
        self.env["ir.module.module"]._load_module_terms(["l10n_vn_tt99_tax"], ["vi_VN"])
        for xmlid, name in (("vn_tax_cit_final", "Quyết toán thuế TNDN"), ("vn_tax_pit_summary", "Thuế TNCN đã khấu trừ"),
                            ("vn_tax_vat_listing", "Bảng kê hoá đơn giá trị gia tăng")):
            self.assertEqual(self.tax_report(xmlid).with_context(lang="vi_VN").name, name)
