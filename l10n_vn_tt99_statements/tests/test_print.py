# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.addons.ledgerline_reports.engine import export
from odoo.tests import tagged

from .common import VnCommon


@tagged("post_install", "-at_install")
class TestStatutoryPrint(VnCommon):
    """BR-VN-09: statutory layout of the printed statements (S-19)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({
            "ledgerline_vn_preparer": "Tran Thi Lan", "ledgerline_vn_chief_accountant": "Le Van Minh",
            "ledgerline_vn_director": "Nguyen Van Hung", "vat": "0312345678"})
        cls.company.ledgerline_cache_enabled = False

    def document(self, report, options, rounding="u"):
        report = self.env.ref(f"l10n_vn_tt99_statements.{report}")
        source = export.ExportSource(report, options, rounding=rounding)
        rows = list(source.iter_rows())
        return source, source.handler._ledgerline_pdf_document(source, rows)

    def html(self, report, options, **kw):
        _source, (xmlid, data) = self.document(report, options, **kw)
        report_action = self.env.ref(xmlid)
        return self.env["ir.actions.report"]._render_qweb_html(report_action, [self.env.ref(f"l10n_vn_tt99_statements.{report}").id], data=data)[0].decode()

    def test_b01_document(self):
        _source, (xmlid, data) = self.document("vn_report_b01", self.as_of("2026-12-31"))
        self.assertEqual(xmlid, "l10n_vn_tt99_statements.action_report_vn_statutory")
        self.assertEqual(data["form"]["number"], "Form No. B 01 - DN")
        self.assertIn("99/2025/TT-BTC", data["form"]["legal"])
        self.assertEqual(data["company"]["vat"], "0312345678")
        self.assertEqual(data["signers"][1][1], "Le Van Minh")
        rows = {row["cells"][0]: row for row in data["rows"] if row["cells"][0]}
        self.assertEqual(rows["280"]["cells"][2], "1.487.000.000")
        self.assertEqual(rows["280"]["cells"][3], "1.200.000.000")
        self.assertEqual(rows["112"]["cells"][2], "-")           # zero is a dash
        self.assertTrue(rows["100"]["bold"])
        self.assertFalse(rows["111"]["bold"])
        self.assertEqual(len(data["numbers"]), len(data["columns"]))

    def test_negative_figures_in_brackets(self):
        # a provision (credit balance on 2294) is a negative figure in brackets
        self.entry("2026-09-01", ("632", 4, 0), ("2294", 0, 4))
        _source, (_xmlid, data) = self.document("vn_report_b01", self.as_of("2026-12-31"))
        rows = {row["cells"][0]: row for row in data["rows"] if row["cells"][0]}
        self.assertEqual(rows["142"]["cells"][2], "(4.000.000)")
        self.assertEqual(rows["142"]["cells"][3], "-")
        handler = self.env["ledgerline.handler.vn.base"]
        self.assertEqual(handler._vn_format_number(-1234567), "(1.234.567)")
        self.assertEqual(handler._vn_format_number(0), "-")
        self.assertEqual(handler._vn_format_number(1234.5, 1), "1.234,5")

    def test_b02_headers_and_period(self):
        source, (_xmlid, data) = self.document("vn_report_b02", self.year_options(2026))
        self.assertEqual([c["label"] for c in data["columns"]][2:], ["Current year", "Previous year"])
        self.assertEqual(data["form"]["period"], "Year 2026")
        self.assertEqual(data["form"]["short_name"], "B02-DN")
        rows = {row["cells"][0]: row for row in data["rows"] if row["cells"][0]}
        self.assertEqual(rows["50"]["cells"][2], "97.000.000")
        self.assertEqual(rows["50"]["cells"][3], "50.000.000")

    def test_b09_document(self):
        """B09: the notes in the statutory layout, text rows and figures of the year and of the year before."""
        _source, (xmlid, data) = self.document("vn_report_b09", self.year_options(2026))
        self.assertEqual(xmlid, "l10n_vn_tt99_statements.action_report_vn_statutory")
        self.assertEqual(data["form"]["number"], "Form No. B 09 - DN")
        self.assertEqual(data["form"]["short_name"], "B09-DN")
        self.assertEqual(data["form"]["period"], "Year 2026")
        self.assertEqual([c["label"] for c in data["columns"]][2:], ["Current year", "Previous year"])
        rows = {row["cells"][0]: row for row in data["rows"] if row["cells"][0]}
        self.assertEqual(rows["110"]["cells"][2], "957.000.000")      # cash at 31/12/2026: 2 + 955
        self.assertEqual(rows["110"]["cells"][3], "950.000.000")      # and at 31/12/2025
        self.assertIn("0312345678", [row["cells"][1] for row in data["rows"]])
        self.assertEqual(len(data["numbers"]), len(data["columns"]))

    def test_b09_template_renders(self):
        html = self.html("vn_report_b09", self.year_options(2026))
        for text in ("NOTES TO THE FINANCIAL STATEMENTS", "Form No. B 09 - DN", "0312345678", "957.000.000"):
            self.assertIn(text, html)

    def test_b03_subtitle_by_method(self):
        _s, (_x, direct) = self.document("vn_report_b03d", self.year_options(2026))
        _s, (_x, indirect) = self.document("vn_report_b03i", self.year_options(2026))
        self.assertEqual(direct["form"]["subtitle"], "(Direct method)")
        self.assertEqual(indirect["form"]["subtitle"], "(Indirect method)")

    def test_trial_balance_is_landscape(self):
        _s, (xmlid, data) = self.document("vn_report_trial_balance", self.year_options(2026))
        self.assertEqual(xmlid, "l10n_vn_tt99_statements.action_report_vn_statutory_landscape")
        self.assertEqual(len(data["columns"]), 6)
        self.assertEqual([h[1] for h in data["group_headers"]], [2, 2, 2])

    def test_template_renders(self):
        html = self.html("vn_report_b01", self.as_of("2026-12-31"))
        for text in ("Reporting entity", "Tran Thi Lan", "Le Van Minh", "Nguyen Van Hung", "1.487.000.000",
                     "STATEMENT OF FINANCIAL POSITION", "0312345678"):
            self.assertIn(text, html)
        self.assertNotIn("Includes draft entries", html)

    def test_draft_banner(self):
        move = self.entry("2026-09-02", ("112", 1, 0), ("711", 0, 1))
        move.button_draft()
        html = self.html("vn_report_b01", self.as_of("2026-12-31", include_draft=True))
        self.assertIn("Includes draft entries", html)

    def test_pdf_export_uses_the_statutory_layout(self):
        source = export.ExportSource(self.env.ref("l10n_vn_tt99_statements.vn_report_b01"), self.as_of("2026-12-31"))
        content, rows = export.render_pdf(source, 10000)
        self.assertTrue(content)
        self.assertGreater(rows, 100)
        self.assertIn(b"STATEMENT OF FINANCIAL POSITION", content)

    def test_vat_return_print(self):
        report = self.env.ref("l10n_vn.form_01_gtgt_report")
        self.assertEqual(report.ledgerline_handler, "ledgerline.handler.vn.tax")
        source = export.ExportSource(report, self.as_of("2026-12-31"))
        document = source.handler._ledgerline_pdf_document(source, list(source.iter_rows()))
        self.assertEqual(document[1]["form"]["number"], "Form No. 01/GTGT")
        self.assertTrue(document[1]["rows"])

    def test_generic_report_keeps_its_layout(self):
        report = self.env.ref("ledgerline_reports.report_general_ledger")
        source = export.ExportSource(report, self.as_of("2026-12-31"))
        self.assertIsNone(source.handler._ledgerline_pdf_document(source, []))

    def test_vietnamese_names(self):
        self.env["res.lang"]._activate_lang("vi_VN")
        self.env["ir.module.module"]._load_module_terms(["l10n_vn_tt99_statements"], ["vi_VN"])
        report = self.env.ref("l10n_vn_tt99_statements.vn_report_b01").with_context(lang="vi_VN")
        self.assertEqual(report.name, "Báo cáo tình hình tài chính (B01-DN)")
        line = self.env.ref("l10n_vn_tt99_statements.vn_b01_l_111").with_context(lang="vi_VN")
        self.assertEqual(line.name, "1. Tiền")
        column = self.env.ref("l10n_vn_tt99_statements.vn_b01_col_balance").with_context(lang="vi_VN")
        self.assertEqual(column.name, "Số cuối kỳ")

    def test_vietnamese_names_of_the_notes(self):
        """The old B09 named stock accounts one position off (151 was "raw materials"); the account decides the row."""
        self.env["res.lang"]._activate_lang("vi_VN")
        self.env["ir.module.module"]._load_module_terms(["l10n_vn_tt99_statements"], ["vi_VN"])
        report = self.env.ref("l10n_vn_tt99_statements.vn_report_b09").with_context(lang="vi_VN")
        self.assertEqual(report.name, "Bản thuyết minh báo cáo tài chính (B09-DN)")
        for xmlid, account, name in (("vn_b09_l_c2_1", "151", "Hàng mua đang đi đường"),
                                     ("vn_b09_l_c2_2", "152", "Nguyên liệu, vật liệu"),
                                     ("vn_b09_l_c2_6", "156", "Hàng hóa")):
            line = self.env.ref(f"l10n_vn_tt99_statements.{xmlid}").with_context(lang="vi_VN")
            self.assertEqual(line.name, name)
            self.assertTrue(line.expression_ids.filtered(lambda e: e.label == "balance").formula.startswith(account))
