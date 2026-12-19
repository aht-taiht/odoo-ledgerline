# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.addons.ledgerline_reports.engine import export
from odoo.tests import tagged

from .common import LedgersCommon

BOOKS = {   # xmlid -> (short name, title, landscape)
    "vn_ledger_s03a": ("S03a-DN", "GENERAL JOURNAL", True),
    "vn_ledger_s03b": ("S03b-DN", "GENERAL LEDGER", False),
    "vn_ledger_s38": ("S38-DN", "ACCOUNT DETAIL LEDGER", True),
    # Appendix III of TT99: S07a-DN detailed cash book, S08-DN demand deposit book, S31-DN detailed ledger of payments
    # with buyers (sellers). The registers by invoice have no form of their own: detail books kept as management needs.
    "vn_ledger_s02c": ("S07a-DN", "DETAILED CASH BOOK", False),
    "vn_ledger_s31": ("S08-DN", "DEMAND DEPOSIT BOOK", False),
    "vn_ledger_s10": ("S31-DN", "DETAILED LEDGER OF PAYMENTS WITH CUSTOMERS", False),
    "vn_ledger_s21": ("S31-DN", "DETAILED LEDGER OF PAYMENTS WITH SUPPLIERS", False),
    "vn_ledger_s07": ("SALES-REG", "SALES REGISTER", False),
    "vn_ledger_s08": ("PURCHASE-REG", "PURCHASE REGISTER", False),
    "vn_ledger_s03a1": ("S03a1-DN", "CASH RECEIPTS JOURNAL", True),
    "vn_ledger_s03a2": ("S03a2-DN", "CASH DISBURSEMENTS JOURNAL", True),
    "vn_ledger_s03a3": ("S03a3-DN", "PURCHASES JOURNAL", False),
    "vn_ledger_s03a4": ("S03a4-DN", "SALES JOURNAL", False),
}


@tagged("post_install", "-at_install")
class TestLedgerPrint(LedgersCommon):
    """Every book prints in the statutory layout of the statements module: form, title, columns, signatures."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({"ledgerline_vn_preparer": "Tran Thi Lan", "ledgerline_vn_chief_accountant": "Le Van Minh",
                           "ledgerline_vn_director": "Nguyen Van Hung", "vat": "0312345678"})

    def document(self, xmlid, year=2026):
        self.company.ledgerline_cache_enabled = False
        source = export.ExportSource(self.ledger(xmlid), self.year_options(year), unfold_all=True)
        rows = list(source.iter_rows())
        return source, source.handler._ledgerline_pdf_document(source, rows)

    def test_every_book_has_its_form(self):
        for xmlid, (short_name, title, landscape) in BOOKS.items():
            _source, document = self.document(xmlid)
            self.assertIsNotNone(document, xmlid)
            xml_id, data = document
            self.assertEqual(data["form"]["short_name"], short_name, xmlid)
            self.assertEqual(data["form"]["title"], title, xmlid)
            self.assertEqual(data["form"]["period"], "Year 2026", xmlid)
            self.assertEqual(xml_id.endswith("landscape"), landscape, xmlid)
            self.assertIn("99/2025/TT-BTC", data["form"]["legal"], xmlid)
            self.assertEqual(data["signers"][1][1], "Le Van Minh")
            numbered = short_name.endswith("-DN")
            self.assertEqual(data["form"]["number"], f"Form No. {short_name}" if numbered else "", xmlid)

    def test_menu_names_carry_the_form_numbers_of_appendix_iii(self):
        names = {xmlid: self.ledger(xmlid).name for xmlid in ("vn_ledger_s02c", "vn_ledger_s31", "vn_ledger_s10",
                                                               "vn_ledger_s21", "vn_ledger_s07", "vn_ledger_s08")}
        self.assertEqual(names, {
            "vn_ledger_s02c": "S07a Cash Book", "vn_ledger_s31": "S08 Bank Book",
            "vn_ledger_s10": "S31 Receivable Ledger", "vn_ledger_s21": "S31 Payable Ledger",
            "vn_ledger_s07": "Sales Register", "vn_ledger_s08": "Purchase Register"})

    def partner_balances(self, xmlid):
        """Labels of the printed columns and the (debit, credit) balance cells of the total row."""
        _source, (_xmlid, data) = self.document(xmlid)
        labels = [(c["group"], c["label"]) for c in data["columns"]]
        return labels, data

    def test_partner_ledgers_print_the_balance_in_debit_and_credit_columns(self):
        """S31-DN has two balance columns, debit and credit: a receivable on the first, a payable on the second."""
        for xmlid, side in (("vn_ledger_s10", 0), ("vn_ledger_s21", 1)):
            labels, data = self.partner_balances(xmlid)
            self.assertEqual(labels[-2:], [("Balance", "Debit"), ("Balance", "Credit")], xmlid)
            self.assertIn(("Transactions", "Debit"), labels, xmlid)
            total = data["rows"][-1]["cells"]
            self.assertTrue(total[-2 + side], xmlid)
            self.assertFalse(total[-1 - side], xmlid)
            self.assertEqual(len(data["numbers"]), len(data["columns"]))

    def test_partner_ledgers_keep_one_balance_column_when_the_company_chooses_it(self):
        self.company.ledgerline_vn_partner_balance_split = False
        labels, _data = self.partner_balances("vn_ledger_s10")
        self.assertNotIn(("Balance", "Debit"), labels)
        self.assertEqual(sum(1 for _group, label in labels if "balance" in label.lower()), 1)

    def test_general_ledger_prints_the_pair_rows(self):
        _source, (_xmlid, data) = self.document("vn_ledger_s03b")
        labels = [c["label"] for c in data["columns"]]
        self.assertIn("Counterpart account", labels)
        position = labels.index("Counterpart account") + 1     # the first column of the table is the row name
        counterparts = {row["cells"][position - 1] for row in data["rows"] if row["cells"] and len(row["cells"]) >= position}
        self.assertTrue({"511", "33311", "112"} <= counterparts)
        self.assertIn("300.000.000", {cell for row in data["rows"] for cell in row["cells"]})

    def test_every_book_renders(self):
        for xmlid in BOOKS:
            _source, (report_xmlid, data) = self.document(xmlid)
            action = self.env.ref(report_xmlid)
            html = self.env["ir.actions.report"]._render_qweb_html(action, [self.ledger(xmlid).id], data=data)[0].decode()
            self.assertIn(data["form"]["title"], html, xmlid)
            self.assertIn("0312345678", html, xmlid)

    def test_vietnamese_names(self):
        self.env["res.lang"]._activate_lang("vi_VN")
        self.env["ir.module.module"]._load_module_terms(["l10n_vn_tt99_ledgers"], ["vi_VN"])
        for xmlid, name in (("vn_ledger_s03b", "Sổ Cái (S03b)"), ("vn_ledger_s02c", "Sổ kế toán chi tiết quỹ tiền mặt (S07a)"),
                            ("vn_ledger_s03a4", "Nhật ký bán hàng (S03a4)")):
            self.assertEqual(self.ledger(xmlid).with_context(lang="vi_VN").name, name)
        column = self.env.ref("l10n_vn_tt99_ledgers.vn_ledger_s03b_col_counterpart").with_context(lang="vi_VN")
        self.assertEqual(column.name, "TK đối ứng")
