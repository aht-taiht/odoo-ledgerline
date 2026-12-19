# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import logging
import os
import time

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL

from ..engine import export

_logger = logging.getLogger(__name__)

FORMATS = [("pdf", "PDF"), ("xlsx", "XLSX"), ("csv", "CSV")]
STATES = [
    ("queued", "Queued"),
    ("running", "Running"),
    ("done", "Ready"),
    ("failed", "Failed"),
    ("cancelled", "Cancelled"),
    ("expired", "Expired"),
]
MAX_STALLED_RESUMES = 3  # a job resumed this many times in a row without progress is failed
MIMETYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "pdf": "application/pdf",
}


class LedgerlineExportJob(models.Model):
    """A report export (instant or background) — `05` §2.1, §3.2, S-03."""

    _name = "ledgerline.export.job"
    _description = "Report Export"
    _inherit = ["mail.thread"]
    _order = "create_date desc, id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    report_id = fields.Many2one("account.report", required=True, index=True, ondelete="cascade")
    options = fields.Json(required=True)
    options_summary = fields.Char()
    file_format = fields.Selection(FORMATS, required=True)
    state = fields.Selection(STATES, required=True, default="queued", index=True, tracking=True)
    progress = fields.Integer(default=0)
    rows_estimated = fields.Integer(string="Rows (estimated)")
    rows_done = fields.Integer(string="Rows")
    attachment_id = fields.Many2one("ir.attachment", ondelete="set null", copy=False)
    file_name = fields.Char()
    file_size = fields.Integer()
    file_size_label = fields.Char(string="Size", compute="_compute_file_size_label")
    user_id = fields.Many2one("res.users", required=True, index=True, default=lambda self: self.env.user,
                              ondelete="cascade", string="Requested by")
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    lang = fields.Char()
    started_at = fields.Datetime()
    finished_at = fields.Datetime()
    expires_at = fields.Datetime(string="Available until")
    error_message = fields.Text()
    cancel_requested = fields.Boolean()
    checkpoint = fields.Json(copy=False, help="Where an interrupted export resumes (technical).")
    stalled_attempts = fields.Integer(copy=False, help="Resumes in a row without any progress (technical).")
    resume_rows = fields.Integer(copy=False, help="Rows done at the last resume (technical).")

    _progress_range = models.Constraint("CHECK(progress BETWEEN 0 AND 100)", "Progress is a percentage.")
    _pending_idx = models.Index("(company_id, state, id) WHERE state IN ('queued', 'running')")
    _user_idx = models.Index("(user_id, create_date)")

    @api.depends("report_id", "file_format")
    def _compute_name(self):
        for job in self:
            job.name = f"{job.report_id.name or ''} · {(job.file_format or '').upper()}"

    @api.depends("file_size")
    def _compute_file_size_label(self):
        for job in self:
            size = job.file_size or 0
            if not size:
                job.file_size_label = ""
            elif size < 1024 * 1024:
                job.file_size_label = f"{size / 1024:.0f} KB"
            else:
                job.file_size_label = f"{size / 1024 / 1024:.1f} MB"

    @api.ondelete(at_uninstall=False)
    def _unlink_except_running(self):
        if any(job.state == "running" for job in self):
            raise UserError(self.env._("Cancel the export before deleting it."))

    def write(self, vals):
        # attachment_id is written by the job itself (instant exports run as the user): it may only point to the
        # file the job produced, otherwise deleting the job would remove someone else's file (BR-SEC-05)
        if vals.get("attachment_id") and not self.env.su:
            attachment = self.env["ir.attachment"].sudo().browse(vals["attachment_id"])  # sudo: ownership check
            if any(attachment.res_model != job._name or attachment.res_id != job.id for job in self):
                raise AccessError(self.env._("An export can only keep the file it produced."))
        return super().write(vals)

    def unlink(self):
        # Files go only once the deletion is allowed (a running job refuses it): a refused deletion must leave the
        # spool a paused export resumes from (F-18)
        files = self._ledgerline_own_files()
        spools = [job._ledgerline_spool_path() for job in self]
        result = super().unlink()
        files.unlink()
        for path in spools:
            if os.path.exists(path):
                os.unlink(path)
        return result

    def _ledgerline_own_files(self):
        """The files these jobs produced. Jobs remove their files with sudo, so a file that does not belong
        to the job (``res_model``/``res_id``) is never removed, whatever ``attachment_id`` holds."""
        files = self.env["ir.attachment"].sudo()  # sudo: job files are removed with the job
        for job in self:
            attachment = job.attachment_id.sudo()
            if attachment.res_model == job._name and attachment.res_id == job.id:
                files |= attachment
        return files

    # ------------------------------------------------------------------ #
    # Actions (S-03)
    # ------------------------------------------------------------------ #
    def action_download(self):
        self.ensure_one()
        if self.state != "done" or not self.attachment_id:
            raise UserError(self.env._("This export has no file to download."))
        return {"type": "ir.actions.act_url", "url": f"/web/content/{self.attachment_id.id}?download=true",
                "target": "self"}

    def action_cancel(self):
        for job in self:
            if job.state == "queued":
                job.state = "cancelled"
            elif job.state == "running":
                job.cancel_requested = True
        self._ledgerline_notify()

    def action_retry(self):
        failed = self.filtered(lambda j: j.state in ("failed", "cancelled"))
        failed.write({"state": "queued", "progress": 0, "error_message": False, "cancel_requested": False})
        if failed:
            self.env.ref("ledgerline_reports.ir_cron_ledgerline_export_runner")._trigger()
        self._ledgerline_notify()

    def action_open_report(self):
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "ledgerline_report", "name": self.report_id.name,
                "context": {"ledgerline_report_id": (self.options or {}).get("root_report_id") or self.report_id.id},
                "params": {"ledgerline_options": (self.options or {}).get("data") or {}}}

    # ------------------------------------------------------------------ #
    # Production
    # ------------------------------------------------------------------ #
    def _ledgerline_source(self):
        self.ensure_one()
        opts = dict(self.options or {})
        report = self.report_id.with_user(self.user_id).with_company(self.company_id).with_context(
            lang=self.lang or self.user_id.lang, allowed_company_ids=opts.get("company_ids") or [self.company_id.id])
        return export.ExportSource(
            report, opts.get("data") or {}, unfolded=opts.get("unfolded") or [], unfold_all=opts.get("unfold_all"),
            hide_zero=opts.get("hide_zero"), rounding=opts.get("rounding") or "u")

    # The rows are first written to a spool file in the filestore, batch by
    # batch, with a checkpoint saved (and committed) after each batch; the file
    # is then rendered from the spool and streamed into the filestore with
    # ``ir.attachment._upload_file``. Nothing grows with the number of rows or
    # the file size, and a run cut by the cron time budget (or a restart)
    # resumes from its last checkpoint (`05` §3.2, NFR-P-12).
    def _ledgerline_spool_path(self):
        self.ensure_one()
        folder = self.env["ir.attachment"]._full_path("ledgerline_spool")
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, f"job-{self.id}.jsonl")

    def _ledgerline_drop_spool(self):
        for job in self:
            path = job._ledgerline_spool_path()
            if os.path.exists(path):
                os.unlink(path)

    def _ledgerline_check_cancel(self):
        self.flush_recordset()
        self.env.cr.execute(SQL("SELECT cancel_requested FROM ledgerline_export_job WHERE id = %s", self.id))
        if self.env.cr.fetchone()[0]:
            raise export.ExportCancelled()

    def _ledgerline_produce(self, commit=None, should_stop=None):
        """Build the file (spool phase then render phase).

        :param commit: ``commit(processed)`` after each batch (cron), or None
        :param should_stop: callable -> bool; True suspends the job at the next
            checkpoint (it stays ``running`` and resumes on the next cron run)
        """
        self.ensure_one()
        job = self
        source = job._ledgerline_source()
        if job.file_format == "pdf":
            content, rows = export.render_pdf(source, job.company_id.ledgerline_pdf_max_rows)
            return job._ledgerline_attach_bytes(source, content, rows)

        checkpoint = dict(job.checkpoint or {})
        spool = job._ledgerline_spool_path()
        if not checkpoint.get("spooled"):
            estimated = max(job.rows_estimated, 1)
            mode = "r+b" if checkpoint and os.path.exists(spool) else "w+b"
            with open(spool, mode) as handle:
                handle.truncate(checkpoint.get("offset", 0) if mode == "r+b" else 0)
                handle.seek(0, os.SEEK_END)
                state = {"rows": checkpoint.get("rows", 0), "position": checkpoint.get("position")}

                def on_checkpoint(position):
                    state["position"] = position

                def on_batch(count):
                    handle.flush()
                    os.fsync(handle.fileno())
                    job._ledgerline_check_cancel()
                    job.write({
                        "checkpoint": {"position": state["position"], "offset": handle.tell(), "rows": state["rows"]},
                        "progress": min(95, int(state["rows"] * 100 / estimated)),
                        "rows_done": state["rows"],
                    })
                    job._ledgerline_notify()
                    if commit:
                        commit(count)
                    if should_stop and should_stop():
                        raise export.ExportSuspended()

                for item in source.iter_rows(resume=checkpoint.get("position"), on_checkpoint=on_checkpoint,
                                             on_batch=on_batch):
                    export.spool_write(handle, item)
                    state["rows"] += 1
                handle.flush()
                os.fsync(handle.fileno())
                job.write({"checkpoint": {"spooled": True, "rows": state["rows"]}, "rows_done": state["rows"]})
                if commit:
                    commit(0)

        # render phase: from the spool to the final file, then streamed into the filestore
        path = export.temp_path(f".{job.file_format}")
        try:
            writer = export.write_xlsx if job.file_format == "xlsx" else export.write_csv
            rows = writer(source, path, rows=export.spool_read(spool))
            job._ledgerline_check_cancel()
            with open(path, "rb") as handle:
                job._ledgerline_attach_stream(source, handle, rows)
        finally:
            if os.path.exists(path):
                os.unlink(path)
        job._ledgerline_drop_spool()
        return job

    def _ledgerline_attach_values(self, source):
        return {
            "name": source.file_name(self.file_format),
            "res_model": self._name,
            "res_id": self.id,
            # CSV is stored as a download, not as "text/*": Odoo would otherwise
            # build a full-text index of the whole file in memory
            "mimetype": MIMETYPES[self.file_format] if self.file_format != "csv" else "application/octet-stream",
        }

    def _ledgerline_attach_stream(self, source, handle, rows):
        # sudo: the file belongs to the job record; access follows the job (BR-SEC-05)
        attachment = self.env["ir.attachment"].sudo()._upload_file(  # sudo: file of the job
            handle, self._ledgerline_attach_values(source))
        return self._ledgerline_done(attachment, rows)

    def _ledgerline_attach_bytes(self, source, content, rows):
        values = dict(self._ledgerline_attach_values(source), raw=content)
        attachment = self.env["ir.attachment"].sudo().create(values)  # sudo: see above
        return self._ledgerline_done(attachment, rows)

    def _ledgerline_done(self, attachment, rows):
        now = fields.Datetime.now()
        self.write({
            "state": "done", "progress": 100, "rows_done": rows, "attachment_id": attachment.id,
            "file_name": attachment.name, "file_size": attachment.file_size, "finished_at": now, "checkpoint": False,
            "expires_at": now + relativedelta(days=self.company_id.ledgerline_export_retention_days or 7),
        })
        return self

    def _ledgerline_run_one(self, commit=None, should_stop=None):
        """Run (or resume) a job and record the outcome (never raises).

        :return: False when the job was suspended to resume later, True otherwise
        """
        self.ensure_one()
        if self.state != "running":
            self.write({"state": "running", "started_at": fields.Datetime.now(), "checkpoint": False,
                        "lang": self.lang or self.user_id.lang, "stalled_attempts": 0, "resume_rows": 0})
            self._ledgerline_drop_spool()
        else:
            # A resume: progress since the last one resets the count. A job whose worker is killed each time (a PDF
            # longer than the cron time limit) would otherwise be picked first for ever and block every export (F-19).
            stalled = 0 if self.rows_done != self.resume_rows else self.stalled_attempts + 1
            self.write({"stalled_attempts": stalled, "resume_rows": self.rows_done})
            if stalled >= MAX_STALLED_RESUMES:
                self.write({"state": "failed", "checkpoint": False, "error_message": self.env._(
                    "The export stopped making progress and was cancelled after %(count)s tries. "
                    "Export fewer rows or use XLSX or CSV instead.", count=stalled)})
                self._ledgerline_drop_spool()
                if commit:
                    commit(0)
                self._ledgerline_notify(final=True)
                return True
        if commit:
            commit(0)
        try:
            self._ledgerline_produce(commit=commit, should_stop=should_stop)
            self._ledgerline_notify(final=True)
        except export.ExportSuspended:
            _logger.info("Ledgerline export %s suspended after %s rows, resumes on the next run",
                         self.id, self.rows_done)
            return False
        except export.ExportCancelled:
            if commit:
                self.env.cr.rollback()
            self.write({"state": "cancelled", "checkpoint": False})
            self._ledgerline_drop_spool()
            self._ledgerline_notify()
        except Exception as error:  # noqa: BLE001 - any failure becomes a readable job error
            _logger.exception("Ledgerline export %s failed", self.id)
            if commit:
                self.env.cr.rollback()
            message = self._ledgerline_error_message(error)
            self.write({"state": "failed", "error_message": message, "checkpoint": False})
            self._ledgerline_drop_spool()
            self._ledgerline_notify(final=True)
        return True

    def _ledgerline_error_message(self, error):
        if isinstance(error, ValueError) and str(error) == "too_large":
            return self.env._("This PDF would be too long. Export the same figures as XLSX or CSV instead.")
        if isinstance(error, UserError):
            return str(error)
        return self.env._("The export could not be completed (%(error)s). Retry is safe.", error=type(error).__name__)

    def _ledgerline_notify(self, final=False):
        for job in self:
            job.user_id._bus_send("ledgerline/export", {
                "id": job.id, "state": job.state, "progress": job.progress, "name": job.name,
                "size": job.file_size, "rows": job.rows_done, "attachment_id": job.attachment_id.id or False,
                "error": job.error_message or "",
            })
            if final and job.state in ("done", "failed"):
                body = (self.env._("Your export is ready: %(name)s · %(rows)s rows.", name=job.name, rows=job.rows_done)
                        if job.state == "done" else
                        self.env._("Export failed: %(name)s. %(reason)s", name=job.name, reason=job.error_message or ""))
                job.message_post(body=body, partner_ids=job.user_id.partner_id.ids, message_type="notification",
                                 subtype_xmlid="mail.mt_note")

    @api.model
    def _ledgerline_run_export_jobs(self, time_budget=None):
        """Cron runner. Resumes interrupted jobs first (``running`` with a
        checkpoint: suspended by the time budget, or cut by a restart), then
        takes queued jobs, at most N running per company. Jobs are locked with
        ``SKIP LOCKED``; a job close to the end of the cron time budget is
        suspended at its next checkpoint and the cron is triggered again."""
        started = time.monotonic()
        cron = self.env["ir.cron"]
        state = {"remaining": float("inf")}

        def commit(processed):
            state["remaining"] = cron._commit_progress(processed)

        def should_stop():
            spent = time.monotonic() - started
            return state["remaining"] < 60 or bool(time_budget and spent > time_budget)

        while True:
            self.env.flush_all()  # the states written by the previous iteration must be visible to SQL
            self.env.cr.execute(SQL(
                """SELECT j.id FROM ledgerline_export_job j
                    JOIN res_company c ON c.id = j.company_id
                   WHERE j.state = 'running'
                      OR (j.state = 'queued'
                          AND (SELECT COUNT(*) FROM ledgerline_export_job r
                                WHERE r.company_id = j.company_id AND r.state = 'running')
                              < COALESCE(c.ledgerline_export_concurrency, 2))
                ORDER BY j.state = 'running' DESC, j.id
                   LIMIT 1
              FOR UPDATE OF j SKIP LOCKED"""))
            row = self.env.cr.fetchone()
            if not row:
                return
            finished = self.browse(row[0])._ledgerline_run_one(commit=commit, should_stop=should_stop)
            commit(1)
            if not finished or should_stop():
                self.env.ref("ledgerline_reports.ir_cron_ledgerline_export_runner")._trigger()
                return

    @api.model
    def _ledgerline_cron_cleanup(self):
        """Expired files (BR-EX-05), report cache and ledger change log (BR-CA-04)."""
        expired = self.search([("state", "=", "done"), ("expires_at", "<", fields.Datetime.now())])
        expired._ledgerline_own_files().unlink()
        expired.write({"state": "expired", "attachment_id": False})
        self.env["ledgerline.report.cache"]._ledgerline_cron_cleanup()
