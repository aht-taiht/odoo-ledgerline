# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import io
import os
from unittest.mock import patch

import openpyxl

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import SQL

from ..engine import export
from .common import LedgerlineCommon


@tagged("post_install", "-at_install")
class TestExport(LedgerlineCommon):
    """BR-EX-01..08, BR-NT-01, AC-G-EX-1: files equal the screen."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.ledgerline_cache_enabled = False
        cls.gl = cls.env.ref("ledgerline_reports.report_general_ledger")
        cls.tb = cls.env.ref("ledgerline_reports.report_trial_balance")

    def screen_rows(self, report, options):
        payload = report.ledgerline_get_report(options)
        rows = 0
        for line in payload["lines"]:
            rows += 1
            group = line.get("group")
            if group and group["count"]:
                rows += group["count"] + (1 if group.get("initial") is not None else 0)
        return payload, rows

    def test_estimate_and_xlsx_equal_screen(self):
        options = self.year_options(2025)
        payload, rows = self.screen_rows(self.gl, options)
        estimate = self.gl.ledgerline_estimate_export(options, {"unfold_all": True})
        self.assertEqual(estimate["rows"], rows)
        self.assertEqual(estimate["mode"], "instant")
        result = self.gl.ledgerline_export(options, "xlsx", {"unfold_all": True})
        self.assertEqual(result["mode"], "instant")
        job = self.env["ledgerline.export.job"].search([], limit=1)
        self.assertEqual(job.state, "done")
        self.assertEqual(job.rows_done, rows)
        book = openpyxl.load_workbook(io.BytesIO(job.attachment_id.raw.content), read_only=True)
        sheet = book.active
        data = list(sheet.iter_rows(values_only=True))
        header_index = next(i for i, r in enumerate(data) if r[1] == "Date")
        body = data[header_index + 1:]
        self.assertEqual(len(body), rows)
        total = body[-1]
        screen_total = self.line_by_id(payload, "H:gl/total")["v"]
        self.assertAlmostEqual(total[5], screen_total[4], places=2)
        self.assertAlmostEqual(total[6], screen_total[5], places=2)

    def test_csv_folded_and_search(self):
        """BR-EX-07, BR-SR-03: CSV of folded report = one row per line; search filters rows."""
        options = self.year_options(2025)
        source = export.ExportSource(self.tb, options)
        text = export.csv_text_for_tests(source)
        self.assertTrue(text.splitlines()[0].startswith("Group code"))
        payload = self.tb.ledgerline_get_report(options)
        self.assertEqual(len(text.splitlines()) - 1, len(payload["lines"]))
        searched = export.ExportSource(self.gl, self.year_options(2025, search="needle3"), unfold_all=True)
        text = export.csv_text_for_tests(searched)
        detail_rows = [line for line in text.splitlines()[1:] if "needle3" in line]
        _total, count = self.oracle_sum(None, "2025-01-01", "2025-12-31", extra=SQL("l.name ILIKE %s", "%needle3%"))
        self.assertEqual(len(detail_rows), count)

    def test_pdf_limit_and_render(self):
        """BR-EX-03: PDF refused above the limit; rendered below."""
        options = self.year_options(2025)
        self.company.ledgerline_pdf_max_rows = 5
        result = self.gl.ledgerline_export(options, "pdf", {"unfold_all": True})
        self.assertEqual(result["mode"], "too_large_for_pdf")
        self.company.ledgerline_pdf_max_rows = 10000
        result = self.tb.ledgerline_export(options, "pdf", {})
        self.assertEqual(result["mode"], "instant")
        job = self.env["ledgerline.export.job"].search([], limit=1)
        content = job.attachment_id.raw.content
        # under tests Odoo renders the HTML instead of calling wkhtmltopdf
        self.assertTrue(content.startswith(b"%PDF") or b"Trial Balance" in content)

    def test_background_job_batches_and_notifications(self):
        """BR-EX-02/08, BR-NT-01: above the threshold a job is queued, then produced in batches."""
        self.company.ledgerline_export_threshold = 10
        options = self.year_options(2025)
        with patch.object(type(self.env["ir.cron"]), "_trigger") as trigger:
            result = self.gl.ledgerline_export(options, "csv", {"unfold_all": True})
        self.assertEqual(result["mode"], "background")
        trigger.assert_called()
        job = self.env["ledgerline.export.job"].browse(result["job_id"])
        self.assertEqual(job.state, "queued")
        sent = []
        with patch.object(type(self.env["res.users"]), "_bus_send", lambda self, t, m, **kw: sent.append((t, m))), \
                patch.object(export.paging, "EXPORT_BATCH", 7):
            job._ledgerline_run_one()
        self.assertEqual(job.state, "done")
        self.assertTrue(job.expires_at)
        self.assertTrue(any(m["state"] == "done" for _t, m in sent))
        self.assertTrue(job.message_ids.filtered(lambda m: self.env.user.partner_id in m.partner_ids))

    def test_cancel_at_batch_boundary(self):
        self.company.ledgerline_export_threshold = 10
        options = self.year_options(2025)
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            result = self.gl.ledgerline_export(options, "xlsx", {"unfold_all": True})
        job = self.env["ledgerline.export.job"].browse(result["job_id"])
        job.cancel_requested = True
        job._ledgerline_run_one()
        self.assertEqual(job.state, "cancelled")
        self.assertFalse(job.attachment_id)

    def test_retention_cleanup_and_access(self):
        """BR-EX-05, BR-SEC-05: expired files are removed; other users cannot read a job."""
        options = self.year_options(2025)
        self.tb.ledgerline_export(options, "csv", {})
        job = self.env["ledgerline.export.job"].search([], limit=1)
        other = new_test_user(self.env, login="ll_other_exp", groups="account.group_account_readonly",
                              company_id=self.company.id, company_ids=[Command.set(self.company.ids)])
        with self.assertRaises(AccessError):
            job.with_user(other).read(["name"])
        job.expires_at = "2000-01-01 00:00:00"
        attachment = job.attachment_id
        self.env["ledgerline.export.job"]._ledgerline_cron_cleanup()
        self.assertEqual(job.state, "expired")
        self.assertFalse(attachment.exists())

    def test_suspend_and_resume(self):
        """`05` §3.2: a job cut at a checkpoint resumes on the next run and gives the same file."""
        self.company.ledgerline_export_threshold = 10
        options = self.year_options(2025)
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            reference = self.env["ledgerline.export.job"].browse(
                self.gl.ledgerline_export(options, "csv", {"unfold_all": True})["job_id"])
            interrupted = self.env["ledgerline.export.job"].browse(
                self.gl.ledgerline_export(options, "csv", {"unfold_all": True})["job_id"])
        with patch.object(export.paging, "EXPORT_BATCH", 7):
            reference._ledgerline_run_one()
            calls = {"n": 0}

            def stop_after_two():
                calls["n"] += 1
                return calls["n"] == 2

            finished = interrupted._ledgerline_run_one(should_stop=stop_after_two)
            self.assertFalse(finished)
            self.assertEqual(interrupted.state, "running")
            self.assertTrue(interrupted.checkpoint)
            self.assertGreaterEqual(interrupted.rows_done, 14)  # 2 batches of 7 items + group/initial rows
            self.assertTrue(interrupted._ledgerline_run_one())
        self.assertEqual(interrupted.state, "done")
        self.assertEqual(interrupted.rows_done, reference.rows_done)
        self.assertEqual(interrupted.attachment_id.raw.content, reference.attachment_id.raw.content)
        self.assertFalse(interrupted.checkpoint)

    def test_runner_resumes_running_jobs_first(self):
        self.company.ledgerline_export_threshold = 10
        options = self.year_options(2025)
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            job = self.env["ledgerline.export.job"].browse(
                self.gl.ledgerline_export(options, "xlsx", {"unfold_all": True})["job_id"])
        with patch.object(export.paging, "EXPORT_BATCH", 7):
            job._ledgerline_run_one(should_stop=lambda: True)
        self.assertEqual(job.state, "running")
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", lambda self, processed=0, **kw: 3600.0), \
                patch.object(type(self.env["ir.cron"]), "_trigger"):
            self.env["ledgerline.export.job"]._ledgerline_run_export_jobs()
        self.assertEqual(job.state, "done")
        book = openpyxl.load_workbook(io.BytesIO(job.attachment_id.raw.content), read_only=True)
        self.assertGreater(book.active.max_row, job.rows_done)


@tagged("post_install", "-at_install")
class TestExportJobFiles(LedgerlineCommon):
    """A job only ever removes the file it produced (BR-SEC-05)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.ledgerline_cache_enabled = False
        cls.gl = cls.env.ref("ledgerline_reports.report_general_ledger")
        cls.auditor = new_test_user(
            cls.env, login="ll_export_auditor", groups="account.group_account_readonly",
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)])
        cls.partner_file = cls.env["ir.attachment"].create({
            "name": "signed-contract.pdf", "raw": b"%PDF-1.4 signed contract",
            "res_model": "res.partner", "res_id": cls.partners[0].id})

    def auditor_job(self):
        result = self.gl.with_user(self.auditor).ledgerline_export(self.year_options(2025), "csv")
        self.assertEqual(result["mode"], "instant")
        job = self.env["ledgerline.export.job"].search([("user_id", "=", self.auditor.id)], limit=1)
        self.assertEqual(job.state, "done")
        return job.with_user(self.auditor)

    def test_user_cannot_point_a_job_at_another_file(self):
        job = self.auditor_job()
        with self.assertRaises(AccessError):
            job.write({"attachment_id": self.partner_file.id})

    def test_deleting_a_job_keeps_files_it_does_not_own(self):
        job = self.auditor_job()
        job.sudo().attachment_id = self.partner_file  # a row pointing elsewhere (older data, direct SQL)
        job.unlink()
        self.assertTrue(self.partner_file.exists())

    def test_cleanup_keeps_files_it_does_not_own(self):
        job = self.auditor_job()
        job.sudo().write({"attachment_id": self.partner_file.id, "expires_at": "2020-01-01 00:00:00"})
        self.env["ledgerline.export.job"]._ledgerline_cron_cleanup()
        self.assertTrue(self.partner_file.exists())
        self.assertEqual(job.sudo().state, "expired")

    def test_refused_deletion_keeps_the_spool_of_a_running_export(self):
        """F-18: deleting a running export is refused; its spool file must still be there to resume from."""
        job = self.env["ledgerline.export.job"].create({
            "report_id": self.gl.id, "file_format": "csv", "options": {"data": {}}, "state": "running"})
        path = job._ledgerline_spool_path()
        with open(path, "w") as handle:
            handle.write("{}\n")
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        with self.assertRaises(UserError):
            job.unlink()
        self.assertTrue(os.path.exists(path))

    def test_job_that_keeps_stalling_is_failed(self):
        """F-19: a job resumed again and again without moving (its worker is killed each time, e.g. a PDF that
        outlives the cron time limit) is failed after three tries, so it stops blocking the other exports."""
        job = self.env["ledgerline.export.job"].create({
            "report_id": self.gl.id, "file_format": "pdf", "options": {"data": {}}, "state": "running"})
        with patch.object(type(job), "_ledgerline_produce", side_effect=export.ExportSuspended) as produce:
            for _attempt in range(3):
                job._ledgerline_run_one()
        self.assertEqual(job.state, "failed")
        self.assertTrue(job.error_message)
        self.assertEqual(produce.call_count, 2)  # the third resume gives up before producing

    def test_job_that_progresses_keeps_resuming(self):
        job = self.env["ledgerline.export.job"].create({
            "report_id": self.gl.id, "file_format": "csv", "options": {"data": {}}, "state": "running"})

        def advance(*_args, **_kwargs):
            job.rows_done += 100
            raise export.ExportSuspended

        with patch.object(type(job), "_ledgerline_produce", side_effect=advance):
            for _attempt in range(6):
                job._ledgerline_run_one()
        self.assertEqual(job.state, "running")
