# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import logging
import time

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain
from odoo.tools import SQL

from ..services.automatch import AutoMatcher, reconcile_deferred

_logger = logging.getLogger(__name__)

# Advisory lock namespace "LLAM" — one auto-match batch at a time per company.
ADVISORY_LOCK_KEY = 0x4C4C414D


class LedgerlineAutomatchRun(models.Model):
    _name = "ledgerline.automatch.run"
    _description = "Auto-match Run"
    _inherit = ["mail.thread"]  # noqa: RUF012 — Odoo class attribute
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    trigger = fields.Selection(
        [("cron", "Scheduled"), ("manual", "Manual"), ("import", "After import")], required=True, default="manual",
    )
    user_id = fields.Many2one("res.users", string="Started by", ondelete="set null", default=lambda self: self.env.user)
    journal_ids = fields.Many2many("account.journal", string="Journals", check_company=True)
    statement_id = fields.Many2one("account.bank.statement", string="Statement", ondelete="set null", check_company=True)
    st_line_ids_scope = fields.Json(string="Transactions in scope")
    state = fields.Selection(
        [("queued", "Queued"), ("running", "Running"), ("done", "Done"), ("failed", "Failed")],
        required=True, default="queued", index=True,
    )
    started_at = fields.Datetime(string="Started")
    finished_at = fields.Datetime(string="Finished")
    duration = fields.Float(compute="_compute_duration", string="Duration (s)")
    total_count = fields.Integer(string="Transactions")
    processed_count = fields.Integer(string="Processed")
    reconciled_count = fields.Integer(string="Reconciled")
    suggested_count = fields.Integer(string="Suggested")
    error_count = fields.Integer(string="Errors")
    last_st_line_id = fields.Integer(help="Resume point when the run stopped at its time limit.")
    error_ids = fields.One2many("ledgerline.automatch.error", "run_id", string="Error details")
    failure_message = fields.Text()

    _pending_idx = models.Index("(company_id, state, id) WHERE state IN ('queued', 'running')")

    @api.depends("trigger")
    def _compute_name(self):
        for run in self:
            run.name = self.env._("Auto-match #%(id)s", id=run.id) if run.id else self.env._("Auto-match")

    @api.depends("started_at", "finished_at")
    def _compute_duration(self):
        now = fields.Datetime.now()
        for run in self:
            end = run.finished_at or (now if run.state == "running" else run.started_at)
            run.duration = (end - run.started_at).total_seconds() if run.started_at and end else 0.0

    @api.model_create_multi
    def create(self, vals_list):
        # A run is processed with the rights of its user, and as the system when it is scheduled or has no user
        # (_ledgerline_process): only the system starts those, and nobody starts a run for someone else.
        if not self.env.su:
            for vals in vals_list:
                if vals.get("trigger") == "cron" or vals.get("user_id", self.env.uid) != self.env.uid:
                    raise AccessError(self.env._("You can only start an auto-match run for yourself."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and {"user_id", "trigger"} & vals.keys():
            raise AccessError(self.env._("The user and the trigger of an auto-match run cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_running(self):
        if any(run.state == "running" for run in self):
            raise UserError(self.env._("A running auto-match cannot be deleted. Wait until it finishes."))

    # ------------------------------------------------------------------
    # Creation
    # ------------------------------------------------------------------
    @api.model
    def _ledgerline_launch(self, trigger, journals=None, st_lines=None, statement=None):
        """Queue a run and wake the runner (manual / after import)."""
        records = journals or st_lines or statement
        company = records.company_id[:1] if records else self.env.company
        run = self.create({
            "company_id": company.id,
            "trigger": trigger,
            "journal_ids": [(6, 0, journals.ids)] if journals else False,
            "statement_id": statement.id if statement else False,
            "st_line_ids_scope": st_lines.ids if st_lines else False,
        })
        self.env.ref("ledgerline_reconcile.ir_cron_ledgerline_automatch_runner")._trigger()
        return run

    @api.model
    def _ledgerline_cron_automatch(self):
        """Daily schedule: one run per company with auto-match journals, then process (BR-AM-01)."""
        journals = self.env["account.journal"].sudo().search([  # sudo: system cron over every company
            ("type", "in", ("bank", "cash", "credit")), ("ledgerline_automatch", "=", True),
        ])
        for company in journals.company_id:
            if not self.sudo().search_count(  # sudo: system cron, the runs have no user
                    [("company_id", "=", company.id), ("state", "in", ("queued", "running"))]):
                self.sudo().create(  # sudo: system cron, the runs have no user
                    {"company_id": company.id, "trigger": "cron", "user_id": False})
        self._ledgerline_run_pending()

    @api.model
    def _ledgerline_run_pending(self):
        """Runner: processes queued/running runs one by one (SKIP LOCKED), batches with a commit."""
        cron = self.env["ir.cron"]
        state = {"remaining": float("inf")}

        def commit(processed):
            state["remaining"] = cron._commit_progress(processed)

        while True:
            self.env.flush_all()
            self.env.cr.execute(SQL(
                """SELECT id FROM ledgerline_automatch_run
                    WHERE state IN ('queued', 'running')
                 ORDER BY state = 'running' DESC, id
                    LIMIT 1
               FOR UPDATE SKIP LOCKED"""))
            row = self.env.cr.fetchone()
            if not row:
                return
            run = self.sudo().browse(row[0])  # sudo: system runner, works with the run's company
            finished = run._ledgerline_process(commit=commit, remaining=lambda: state["remaining"])
            if not finished:
                self.env.ref("ledgerline_reconcile.ir_cron_ledgerline_automatch_runner")._trigger()
                return

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------
    def _ledgerline_domain(self):
        self.ensure_one()
        company = self.company_id
        Journal = self.env["account.journal"]
        journals = self.journal_ids or Journal.search([
            ("company_id", "=", company.id), ("type", "in", ("bank", "cash", "credit")),
            ("ledgerline_automatch", "=", True),
        ])
        if self.trigger == "cron":
            journals = journals.filtered("ledgerline_automatch")
        domain = Domain([
            ("company_id", "=", company.id),
            ("journal_id", "in", journals.ids),
            ("is_reconciled", "=", False),
            ("state", "=", "posted"),
            ("move_id.review_state", "not in", ("todo", "anomaly")),
            ("date", "<=", fields.Date.context_today(self)),
        ])
        lock = max(company.fiscalyear_lock_date or fields.Date.to_date("1900-01-01"),
                   company.hard_lock_date or fields.Date.to_date("1900-01-01"))
        domain &= Domain("date", ">", lock)
        if self.st_line_ids_scope:
            domain &= Domain("id", "in", self.st_line_ids_scope)
        elif self.statement_id:
            domain &= Domain("statement_id", "=", self.statement_id.id)
        return domain

    def _ledgerline_process(self, commit=None, remaining=None):
        """Process one run in batches. Returns False when stopped by the time budget (resumed later)."""
        self.ensure_one()
        run = self
        commit = commit or (lambda processed: self.env["ir.cron"]._commit_progress(processed))
        remaining = remaining or (lambda: float("inf"))
        company = run.company_id
        context = dict(self.env.context, allowed_company_ids=[company.id])
        if run.user_id and run.trigger != "cron":
            # Manual / after import: the user's rights, record rules and lock exceptions apply.
            user = run.user_id
            env = self.env(user=user.id, su=False, context=dict(context, tz=user.tz or "UTC", lang=user.lang or "en_US"))
        else:
            env = self.env(su=True, context=context)  # su: scheduled system run over the company
        StLine = env["account.bank.statement.line"]
        budget = company.ledgerline_automatch_time_budget or 600
        batch_size = max(company.ledgerline_automatch_batch_size or 200, 1)
        started = time.monotonic()
        batch_savepoint = None
        try:
            domain = run.with_env(env)._ledgerline_domain()
            if run.state == "queued":
                run.write({
                    "state": "running", "started_at": fields.Datetime.now(),
                    "total_count": StLine.search_count(domain),
                })
                commit(0)
            matcher = AutoMatcher(env, company)
            while True:
                ids = StLine.search(domain & Domain("id", ">", run.last_st_line_id), order="id", limit=batch_size).ids
                if not ids:
                    break
                self.env.cr.execute(SQL("SELECT pg_try_advisory_xact_lock(%s, %s)", ADVISORY_LOCK_KEY, company.id))
                if not self.env.cr.fetchone()[0]:
                    _logger.info("Auto-match %s: another batch of company %s is running, retry later", run.id, company.id)
                    return False
                counts = {"reconciled": 0, "suggested": 0, "none": 0, "error": 0}
                errors = []
                batch_savepoint = self.env.cr.savepoint()
                deferred = []
                post = []
                for st_line in StLine.browse(ids):
                    if not st_line.try_lock_for_update():
                        continue  # a user is working on it right now
                    try:
                        with self.env.cr.savepoint():
                            outcome = matcher.process(st_line, run=run, deferred=deferred, post=post)
                    except Exception as error:
                        outcome = "error"
                        message = getattr(error, "args", [str(error)])[0] if error.args else str(error)
                        errors.append({"run_id": run.id, "st_line_id": st_line.id, "message": str(message)})
                        _logger.debug("Auto-match error on transaction %s", st_line.id, exc_info=True)
                    counts[outcome] += 1
                try:
                    with self.env.cr.savepoint():
                        matcher.flush_post(post, run=run)
                except Exception as error:  # noqa: BLE001 — a partner write failed: the batch goes on
                    errors.append({"run_id": run.id, "st_line_id": post[0][0].id if post else False,
                                   "message": str(error.args[0] if error.args else error)})
                    counts["error"] += 1
                for st_line, message in reconcile_deferred(env, deferred):
                    counts["reconciled"] -= 1
                    counts["error"] += 1
                    errors.append({"run_id": run.id, "st_line_id": st_line.id, "message": message})
                matcher.used_aml_ids.clear()  # reconciled now: excluded by the matching domain
                batch_savepoint.close(rollback=False)
                if errors:
                    self.env["ledgerline.automatch.error"].sudo().create(errors)  # sudo: run log
                run.write({
                    "processed_count": run.processed_count + len(ids),
                    "reconciled_count": run.reconciled_count + counts["reconciled"],
                    "suggested_count": run.suggested_count + counts["suggested"],
                    "error_count": run.error_count + counts["error"],
                    "last_st_line_id": ids[-1],
                })
                commit(len(ids))
                env.invalidate_all()
                if time.monotonic() - started > budget or remaining() < 60:
                    return False
            run.write({"state": "done", "finished_at": fields.Datetime.now()})
            run._ledgerline_notify()
            commit(0)
            return True
        except Exception as error:
            _logger.exception("Auto-match run %s failed", run.id)
            if batch_savepoint is not None and not batch_savepoint.closed:
                batch_savepoint.close(rollback=True)  # the unfinished batch only
            self.env.invalidate_all()
            run.write({"state": "failed", "finished_at": fields.Datetime.now(), "failure_message": str(error)})
            run._ledgerline_notify()
            commit(0)
            return True

    def _ledgerline_notify(self):
        """BR-NT-02: bus + Inbox for manual / after-import runs; scheduled runs only log."""
        for run in self:
            if run.trigger == "cron" or not run.user_id:
                continue
            if run.state == "failed":
                body = self.env._("Auto-match failed: %(reason)s", reason=run.failure_message or "")
            else:
                body = self.env._(
                    "Auto-match: %(reconciled)s of %(total)s transactions reconciled, %(errors)s errors.",
                    reconciled=run.reconciled_count, total=run.processed_count, errors=run.error_count,
                )
            run.user_id._bus_send("ledgerline/automatch", {
                "id": run.id, "state": run.state, "message": body, "errors": run.error_count,
                "reconciled": run.reconciled_count, "total": run.processed_count,
                "statement_id": run.statement_id.id or False,
            })
            run.message_post(body=body, partner_ids=run.user_id.partner_id.ids, message_type="notification",
                             subtype_xmlid="mail.mt_note")

    @api.model
    def _ledgerline_cron_cleanup(self):
        """Weekly: runs older than 90 days, suggestions of reconciled transactions."""
        limit = fields.Datetime.subtract(fields.Datetime.now(), days=90)
        self.search([("create_date", "<", limit), ("state", "in", ("done", "failed"))]).unlink()
        self.env["ledgerline.match.suggestion"].search([("st_line_id.is_reconciled", "=", True)]).unlink()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_open_error_transactions(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Transactions with errors"),
            "res_model": "account.bank.statement.line",
            "views": [(self.env.ref("ledgerline_reconcile.ledgerline_bank_statement_line_view_list").id, "list"),
                      (False, "form")],
            "domain": [("id", "in", self.error_ids.st_line_id.ids)],
        }

    def action_run_again(self):
        """Run auto-match now (Full Accounting+ from the list header)."""
        run = self.env["ledgerline.automatch.run"]._ledgerline_launch("manual")
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"type": "info", "message": self.env._("Auto-match is running…"), "next": {
                "type": "ir.actions.act_window", "res_model": self._name, "res_id": run.id,
                "views": [(False, "form")],
            }},
        }
