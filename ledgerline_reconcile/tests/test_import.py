# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import base64
import datetime
from io import BytesIO

from odoo.addons.ledgerline_reconcile.parsers import sniff
from odoo.exceptions import UserError
from odoo.tests import Form, tagged
from odoo.tools.binary import BinaryBytes

from .common import D, LedgerlineReconcileCommon

CSV_SIGNED = """Date,Description,Amount,Reference,Balance
2026-10-01,CK TU CTY TAN PHU INV/2026/00398,9750.00,FT1,1009750.00
2026-10-01,PHI QUAN LY TAI KHOAN,-22.00,FT2,1009728.00
2026-10-02,TT HOA DON BILL/2026/0081,-12300.00,FT3,997428.00
"""

CSV_VN = """Ngày GD;Diễn giải;Ghi nợ;Ghi có;Số dư;Tên đơn vị đối ứng
01/11/2026;CK TU CTY TAN PHU;;9.750.000;1.259.750.000;CONG TY TNHH TAN PHU
01/11/2026;PHI QUAN LY TAI KHOAN;22.000;;1.259.728.000;
13/11/2026;TT HOA DON BILL;12.300.000;;1.247.428.000;CONG TY GO VIET
"""


@tagged("post_install", "-at_install")
class TestImport(LedgerlineReconcileCommon):
    """BR-IM-01..07, AC-21.1..4: sniffing, mapping, checks, duplicates, statement creation."""

    def _wizard(self, content, name="statement.csv", journal=None):
        data = content.encode("utf-8") if isinstance(content, str) else content
        wizard = self.env["ledgerline.statement.import"].create({
            "journal_id": (journal or self.bank).id,
            "file_data": base64.b64encode(data).decode(),
            "file_name": name,
        })
        wizard.action_upload()
        return wizard

    def test_sniff_helpers(self):
        """BR-IM-01: number formats, dates, header keywords, Vietnamese titles."""
        self.assertEqual(sniff.detect_number_format(["1.234.567,89", "22,50"]), (",", "."))
        self.assertEqual(sniff.detect_number_format(["22.000", "1.259.750.000"]), (",", "."))
        self.assertEqual(sniff.detect_number_format(["1,234.50", "22.10"]), (".", ","))
        self.assertEqual(sniff.parse_number("(1,234.50)", ".", ","), -1234.5)
        self.assertEqual(sniff.parse_number("9.750.000 ₫", ",", "."), 9750000.0)
        formats, ambiguous = sniff.detect_date_formats(["03/04/2026", "05/06/2026"])
        self.assertTrue(ambiguous)
        formats, ambiguous = sniff.detect_date_formats(["13/04/2026", "05/06/2026"])
        self.assertEqual(formats, ["%d/%m/%Y"])
        guessed = sniff.guess_columns(["Ngày GD", "Số tham chiếu", "Diễn giải", "Ghi nợ", "Ghi có", "Số dư",
                                       "Tên đơn vị đối ứng", "Số TK đối ứng"])
        self.assertEqual(guessed["date"], "Ngày GD")
        self.assertEqual(guessed["debit"], "Ghi nợ")
        self.assertEqual(guessed["credit"], "Ghi có")
        self.assertEqual(guessed["balance"], "Số dư")
        self.assertEqual(guessed["account_number"], "Số TK đối ứng")
        self.assertEqual(guessed["partner_name"], "Tên đơn vị đối ứng")
        self.assertEqual(guessed["label"], "Diễn giải")

    def test_csv_import_creates_statement(self):
        """UC-21 main flow: preview, import, statement with running balance, auto-match queued."""
        wizard = self._wizard(CSV_SIGNED)
        self.assertEqual(wizard.state, "map")
        self.assertEqual(wizard.rows_total, 3)
        self.assertEqual(wizard.rows_ok, 3)
        self.assertTrue(wizard.can_import)
        self.assertTrue(wizard.balance_ok)
        self.assertAlmostEqual(wizard.balance_start, 1000000.0)
        self.assertAlmostEqual(wizard.balance_end, 997428.0)
        self.assertEqual(len(wizard.line_ids), 3)
        action = wizard.action_import()
        statement = self.env["account.bank.statement"].browse(action["context"]["ledgerline_statement_id"])
        self.assertEqual(len(statement.line_ids), 3)
        self.assertAlmostEqual(statement.balance_start, 1000000.0)
        self.assertAlmostEqual(statement.balance_end_real, 997428.0)
        self.assertTrue(statement.is_complete)
        self.assertTrue(statement.attachment_ids)
        self.assertEqual(sorted(statement.line_ids.mapped("ref")), ["FT1", "FT2", "FT3"])
        run = self.env["ledgerline.automatch.run"].browse(action["context"]["ledgerline_run_id"])
        self.assertEqual(run.trigger, "import")
        self.assertEqual(sorted(run.st_line_ids_scope), sorted(statement.line_ids.ids))
        mapping = self.bank.ledgerline_import_mapping_id
        self.assertTrue(mapping, "mapping saved for the journal")
        self.assertEqual(self.bank.bank_statements_source, "ledgerline_file_import")

    def test_basic_user_imports_a_first_statement(self):
        """F-20: the first import of a journal saves the mapping on it, also for a user who cannot edit journals."""
        wizard = self.env["ledgerline.statement.import"].with_user(self.basic).create({
            "journal_id": self.bank.id, "file_name": "statement.csv",
            "file_data": base64.b64encode(CSV_SIGNED.encode("utf-8")).decode()})
        wizard.action_upload()
        action = wizard.action_import()
        statement = self.env["account.bank.statement"].browse(action["context"]["ledgerline_statement_id"])
        self.assertEqual(len(statement.line_ids), 3)
        self.assertTrue(self.bank.ledgerline_import_mapping_id)

    def test_reimport_is_duplicate_and_mapping_reused(self):
        """AC-21.2 / AC-21.3: same file again → 0 new, every row duplicate; mapping applied automatically."""
        self._wizard(CSV_SIGNED).action_import()
        wizard = self._wizard(CSV_SIGNED)
        self.assertEqual(wizard.mapping_id, self.bank.ledgerline_import_mapping_id)
        self.assertTrue(wizard.mapping_info)
        self.assertEqual(wizard.rows_duplicate, 3)
        self.assertEqual(wizard.rows_ok, 0)
        self.assertFalse(wizard.can_import)

    def test_duplicates_count_multiplicity(self):
        """BR-IM-04: two identical rows in the file are duplicates only if the journal has two already."""
        self._st_line(-22.0, label="PHI QUAN LY TAI KHOAN", day=D(2026, 10, 1), ref="FT2")
        content = CSV_SIGNED + "2026-10-01,PHI QUAN LY TAI KHOAN,-22.00,FT2,997406.00\n"
        wizard = self._wizard(content)
        self.assertEqual(wizard.rows_duplicate, 1)
        self.assertEqual(wizard.rows_ok, 3)

    def test_vietnamese_debit_credit_semicolon(self):
        """AC-21.4: Debit/Credit columns, ';', DD/MM/YYYY, thousands '.', amount = credit − debit."""
        vnd_journal = self.bank
        wizard = self._wizard(CSV_VN.encode("utf-8"), journal=vnd_journal)
        self.assertEqual(wizard.delimiter, ";")
        self.assertEqual(wizard.amount_mode, "debit_credit")
        self.assertEqual(wizard.date_format, "%d/%m/%Y")
        self.assertEqual((wizard.decimal_separator, wizard.thousands_separator), (",", "."))
        self.assertEqual(wizard.rows_ok, 3)
        self.assertAlmostEqual(wizard.amount_in, 9750000.0)
        self.assertAlmostEqual(wizard.amount_out, -12322000.0)
        wizard.action_import()
        line = self.env["account.bank.statement.line"].search([("payment_ref", "=", "TT HOA DON BILL")])
        self.assertAlmostEqual(line.amount, -12300000.0)
        self.assertEqual(line.partner_name, "CONG TY GO VIET")
        self.assertEqual(line.date, D(2026, 11, 13))

    def test_encoding_cp1258(self):
        """BR-IM-01: Windows-1258 file is decoded."""
        content = "Date,Description,Amount\n2026-10-03,Thanh toan hoa don,100\n"
        wizard = self._wizard(content.encode("cp1258"))
        self.assertEqual(wizard.rows_ok, 1)

    def test_invalid_rows_and_skip(self):
        """BR-IM-03 / UC-21 4a: invalid date blocks until "Skip invalid rows"; zero amount skipped."""
        content = CSV_SIGNED + "31/11/2026,BAD DATE,10.00,FT4,\n2026-10-05,ZERO,0,FT5,\n"
        wizard = self._wizard(content)
        self.assertEqual(wizard.rows_error, 1)
        self.assertEqual(wizard.rows_skipped, 1)
        self.assertIn("is not a valid date", wizard.error_message)
        self.assertFalse(wizard.can_import)
        with self.assertRaises(UserError):
            wizard.action_import()
        wizard.skip_invalid = True
        self.assertTrue(wizard.can_import)
        action = wizard.action_import()
        statement = self.env["account.bank.statement"].browse(action["context"]["ledgerline_statement_id"])
        self.assertEqual(len(statement.line_ids), 3)

    def test_ambiguous_dates(self):
        """BR-IM-01: 03/04 could be two dates → Import locked until the format is chosen."""
        content = "Date,Description,Amount\n03/04/2026,A,10\n05/06/2026,B,20\n"
        wizard = self._wizard(content)
        self.assertTrue(wizard.ambiguous_date)
        self.assertFalse(wizard.can_import)
        self.assertIn("Ambiguous", wizard.blocking_message)
        with Form(wizard, view="ledgerline_reconcile.ledgerline_statement_import_view_form_map") as form:
            form.date_format = "%m/%d/%Y"
        self.assertFalse(wizard.ambiguous_date)
        self.assertTrue(wizard.can_import)
        wizard.action_import()
        self.assertTrue(self.env["account.bank.statement.line"].search([("payment_ref", "=", "A"),
                                                                       ("date", "=", D(2026, 3, 4))]))

    def test_missing_column_and_currency(self):
        """BR-IM-02 required columns; BR-IM-05 foreign currency without amount in currency is blocked."""
        wizard = self._wizard("When,What\n2026-10-01,Something\n")
        self.assertIn("Map a column to", wizard.blocking_message)
        self.assertFalse(wizard.can_import)
        other = "EUR" if self.currency.name != "EUR" else "GBP"
        self.env["res.currency"].search([("name", "=", other)]).active = True
        wizard = self._wizard(f"Date,Description,Amount,Currency\n2026-10-01,X,10,{other}\n")
        self.assertIn("Amount in currency", wizard.blocking_message)
        self.assertFalse(wizard.can_import)

    def test_running_balance_break_and_end_mismatch(self):
        """BR-IM-06: break in the running balance reported with the row number."""
        content = CSV_SIGNED.replace("997428.00", "990000.00")
        wizard = self._wizard(content)
        self.assertFalse(wizard.balance_ok)
        self.assertIn("breaks at row 4", wizard.balance_message)

    def test_xlsx_with_title_rows(self):
        """XLSX: header row detected below bank title lines, dates as cells, second import duplicates."""
        import openpyxl

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(["SAO KE TAI KHOAN"])
        sheet.append(["Account 0071000456789"])
        sheet.append([])
        sheet.append(["Ngày GD", "Số tham chiếu", "Diễn giải", "Ghi nợ", "Ghi có", "Số dư"])
        sheet.append([datetime.datetime(2026, 11, 1), "FT1", "CK TU CTY A", None, 9750000, 1259750000])
        sheet.append([datetime.datetime(2026, 11, 2), "FT2", "PHI", 22000, None, 1259728000])
        buffer = BytesIO()
        workbook.save(buffer)
        wizard = self._wizard(buffer.getvalue(), name="vcb.xlsx")
        self.assertEqual(wizard.file_kind, "xlsx")
        self.assertEqual(wizard.header_row, 4)
        self.assertEqual(wizard.rows_ok, 2)
        self.assertTrue(wizard.balance_ok)
        wizard.action_import()
        again = self._wizard(buffer.getvalue(), name="vcb.xlsx")
        self.assertEqual(again.rows_duplicate, 2)

    def test_file_too_large_and_unreadable(self):
        """BR-IM-01: > 10 MB refused; .xls refused with advice."""
        big = b"Date,Description,Amount\n" + b"2026-10-01,X,1\n" * (11 * 1024 * 1024 // 15)
        with self.assertRaisesRegex(UserError, "larger than 10 MB"):
            self._wizard(big)
        with self.assertRaisesRegex(UserError, "xlsx"):
            self._wizard(b"\xd0\xcf\x11\xe0 old excel", name="old.xls")

    def test_dropped_file_on_dashboard(self):
        """S-17: a CSV dropped on the bank card opens Map & check."""
        attachment = self.env["ir.attachment"].create({"name": "drop.csv", "raw": BinaryBytes(CSV_SIGNED.encode())})
        action = self.bank.create_document_from_attachment(attachment.ids)
        self.assertEqual(action["res_model"], "ledgerline.statement.import")
        self.assertEqual(self.env["ledgerline.statement.import"].browse(action["res_id"]).rows_ok, 3)
