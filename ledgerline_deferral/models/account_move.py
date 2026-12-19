# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from __future__ import annotations

from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import RedirectWarning, UserError
from odoo.tools import format_date

SYNC_MOVE_LIMIT = 200
INVOICE_TYPES = ("out_invoice", "out_refund", "out_receipt", "in_invoice", "in_refund", "in_receipt")
DEFERRAL_ROLES = ("origin", "recognition", "reversed", "unwind", "period", "period_reversal")


class AccountMove(models.Model):
    _inherit = "account.move"

    ledgerline_deferral_origin_move_id = fields.Many2one(
        "account.move", string="Deferred Document", copy=False, readonly=True,
        # restrict: deferral entries kept after a reversal (hashed, locked) are in the books; deleting the
        # document must not remove them through the database link
        index="btree_not_null", ondelete="restrict",
        help="Invoice or bill whose schedule produced this deferral entry.")
    ledgerline_deferral_move_ids = fields.One2many(
        "account.move", "ledgerline_deferral_origin_move_id", string="All Deferral Entries")
    ledgerline_deferral_move_count = fields.Integer(
        compute="_compute_ledgerline_deferral_move_count", string="Deferral Entries")
    ledgerline_deferral_role = fields.Selection(
        [
            ("origin", "Deferral"),
            ("recognition", "Recognition"),
            ("reversed", "Reversed deferral"),
            ("unwind", "Deferral reversal"),
            ("period", "Period-end deferral"),
            ("period_reversal", "Period-end deferral reversal"),
        ],
        copy=False, readonly=True, string="Deferral Type")
    ledgerline_deferral_kind = fields.Selection(
        [("expense", "Deferred Expense"), ("revenue", "Deferred Revenue")],
        copy=False, readonly=True)
    ledgerline_deferral_batch_id = fields.Many2one(
        "ledgerline.deferral.batch", copy=False, index="btree_not_null", ondelete="set null")
    ledgerline_deferral_state = fields.Selection(
        [("pending", "Pending"), ("generated", "Generated"), ("failed", "Failed")],
        copy=False, readonly=True, tracking=True,
        help="Status of the automatic deferral entries of this document.")

    _ledgerline_deferral_pending_idx = models.Index(
        "(company_id, id) WHERE ledgerline_deferral_state = 'pending'")

    # ------------------------------------------------------------------ #
    # Views / smart buttons
    # ------------------------------------------------------------------ #
    @api.depends("ledgerline_deferral_move_ids")
    def _compute_ledgerline_deferral_move_count(self):
        ids = [ident for ident in self.ids if isinstance(ident, int)]
        counts = {}
        if ids:
            groups = self.env["account.move"]._read_group(
                [("ledgerline_deferral_origin_move_id", "in", ids),
                 ("ledgerline_deferral_role", "in", ("origin", "recognition"))],
                ["ledgerline_deferral_origin_move_id"], ["__count"])
            counts = {move.id: count for move, count in groups}
        for move in self:
            move.ledgerline_deferral_move_count = counts.get(move.id, 0)

    def action_ledgerline_open_deferral_entries(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "ledgerline_deferral.ledgerline_deferral_move_action")
        action["domain"] = [("ledgerline_deferral_origin_move_id", "=", self.id)]
        action["context"] = {"create": 0}
        return action

    def action_ledgerline_open_deferred_document(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "res_id": self.ledgerline_deferral_origin_move_id.id,
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "current",
        }

    def action_ledgerline_retry_deferral(self):
        invoices = self.filtered(lambda move: move.ledgerline_deferral_state == "failed")
        if not invoices:
            return False
        invoices.write({"ledgerline_deferral_state": "pending"})
        cron = self.env.ref("ledgerline_deferral.ir_cron_ledgerline_deferral_generate", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()  # sudo: the cron belongs to the administrator
        return True

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _ledgerline_deferral_lines(self):
        self.ensure_one()
        return self.invoice_line_ids.filtered(
            lambda line: line.display_type == "product" and line.ledgerline_deferral_start_date)

    def _ledgerline_deferral_lines_by_kind(self):
        grouped = defaultdict(lambda: self.env["account.move.line"])
        for line in self._ledgerline_deferral_lines():
            if line.ledgerline_deferral_kind:
                grouped[line.ledgerline_deferral_kind] |= line
        return grouped

    def _ledgerline_deferral_document_name(self):
        self.ensure_one()
        return self.name if self.name and self.name != "/" else self.display_name

    # ------------------------------------------------------------------ #
    # Posting: validation, generation
    # ------------------------------------------------------------------ #
    def _post(self, soft=True):
        invoices = self.filtered(lambda move: move.is_invoice(include_receipts=True))
        if invoices:
            invoices._ledgerline_deferral_validate()
        result = super()._post(soft=soft)
        if result:
            result._ledgerline_deferral_after_post()
        return result

    def _ledgerline_deferral_validate(self):
        errors = []
        missing = False
        for invoice in self:
            lines = invoice._ledgerline_deferral_lines()
            if not lines:
                continue
            company = invoice.company_id
            for line in lines:
                kind = line.ledgerline_deferral_kind
                if not kind:
                    errors.append(self.env._(
                        "Line '%(line)s' has deferral dates but its account %(account)s is not an income or expense account.",
                        line=line.name or line.display_name, account=line.account_id.display_name))
                    continue
                config = company._ledgerline_deferral_get_config(kind)
                if config["mode"] == "on_validation" and not (config["journal_id"] and config["account_id"]):
                    missing = True
        if missing:
            raise RedirectWarning(
                self.env._("Set the deferred expense or revenue account and journal in Settings to defer invoice lines."),
                self.env.ref("account.action_account_config").id,
                self.env._("Settings"),
            )
        if errors:
            raise UserError("\n".join(errors))

    def _ledgerline_deferral_expected_move_count(self):
        total = 0
        for invoice in self:
            company = invoice.company_id
            for kind, lines in invoice._ledgerline_deferral_lines_by_kind().items():
                config = company._ledgerline_deferral_get_config(kind)
                dates = set()
                for line in lines:
                    dates.update(date for date, _amount in line._ledgerline_deferral_schedule(config))
                if dates:
                    total += 1 + len(dates)
        return total

    def _ledgerline_deferral_after_post(self):
        invoices = self.filtered(lambda move: (
            move.state == "posted"
            and move.is_invoice(include_receipts=True)
            and move._ledgerline_deferral_lines()
            and not move.ledgerline_deferral_state
        ))
        invoices = invoices.filtered(lambda move: all(
            move.company_id._ledgerline_deferral_get_config(kind)["mode"] == "on_validation"
            for kind in move._ledgerline_deferral_lines_by_kind()
        ))
        if not invoices:
            return
        limit = self.env["ir.config_parameter"].sudo().get_int(  # sudo: system parameter, read only
            "ledgerline_deferral.sync_move_limit", SYNC_MOVE_LIMIT)
        if invoices._ledgerline_deferral_expected_move_count() <= limit:
            invoices._ledgerline_generate_deferrals()
            return
        invoices.write({"ledgerline_deferral_state": "pending"})
        for invoice in invoices:
            invoice.message_post(body=self.env._(
                "Deferral entries for %(document)s are being generated in the background.",
                document=invoice._ledgerline_deferral_document_name()))
        cron = self.env.ref("ledgerline_deferral.ir_cron_ledgerline_deferral_generate", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()  # sudo: the cron belongs to the administrator

    # ------------------------------------------------------------------ #
    # Generation (F-DF-03)
    # ------------------------------------------------------------------ #
    def _ledgerline_generate_deferrals(self):
        """Create the origin and recognition entries of the invoices in ``self``."""
        for invoice in self:
            if invoice.state != "posted" or invoice.ledgerline_deferral_state == "generated":
                continue
            lines = invoice._ledgerline_deferral_lines()
            if not lines:
                continue
            active = invoice.ledgerline_deferral_move_ids.filtered(
                lambda move: move.ledgerline_deferral_role in ("origin", "recognition")
                and move.state != "cancel")
            if active:
                invoice.ledgerline_deferral_state = "generated"
                continue
            invoice._ledgerline_deferral_create_entries()

    def _ledgerline_deferral_create_entries(self):
        self.ensure_one()
        company = self.company_id
        document = self._ledgerline_deferral_document_name()
        future_posting = company.ledgerline_deferral_future_posting
        vals_list = []
        not_deferred = []
        for kind, lines in self._ledgerline_deferral_lines_by_kind().items():
            config = company._ledgerline_deferral_get_config(kind)
            journal = config["journal_id"]
            deferral_account = config["account_id"]
            if not journal or not deferral_account:
                raise UserError(self.env._(
                    "Set the deferred %(kind)s account and journal in Settings to defer this document.",
                    kind=kind))
            schedules = []
            for line in lines:
                schedule = line._ledgerline_deferral_schedule(config)
                if schedule:
                    schedules.append((line, schedule))
                else:
                    not_deferred.append(line)
            if not schedules:
                continue
            label = self.env._("Deferral of %(document)s", document=document)
            origin_lines = []
            for line, _schedule in schedules:
                origin_lines.extend(self._ledgerline_deferral_line_pair(
                    company, line, -line.balance, label, journal_analytic=True))
            vals_list.append({
                "move_type": "entry",
                "journal_id": journal.id,
                "company_id": company.id,
                "date": self.date,
                "ref": self.env._("Deferral of %(document)s", document=document),
                "line_ids": [Command.create(values) for values in origin_lines],
                "ledgerline_deferral_origin_move_id": self.id,
                "ledgerline_deferral_role": "origin",
                "ledgerline_deferral_kind": kind,
            })
            by_date = defaultdict(list)
            for line, schedule in schedules:
                for date, amount in schedule:
                    by_date[date].append((line, amount))
            dates = sorted(by_date)
            for index, date in enumerate(dates, start=1):
                move_lines = []
                for line, amount in by_date[date]:
                    move_lines.extend(self._ledgerline_deferral_line_pair(
                        company, line, amount, label,
                        journal_analytic=True, deferral_account=deferral_account))
                vals_list.append({
                    "move_type": "entry",
                    "journal_id": journal.id,
                    "company_id": company.id,
                    "date": date,
                    "ref": self.env._(
                        "Deferral of %(document)s (%(index)s/%(count)s)",
                        document=document, index=index, count=len(dates)),
                    "line_ids": [Command.create(values) for values in move_lines],
                    "ledgerline_deferral_origin_move_id": self.id,
                    "ledgerline_deferral_role": "recognition",
                    "ledgerline_deferral_kind": kind,
                })
            lock_message = company._ledgerline_deferral_check_lock(
                journal, [values["date"] for values in vals_list if values["journal_id"] == journal.id])
            if lock_message:
                raise UserError(lock_message)

        if not vals_list:
            self.write({"ledgerline_deferral_state": "generated"})
            for line in not_deferred:
                self.message_post(body=self.env._(
                    "Line '%(line)s' was not deferred: its whole period falls in the invoice period.",
                    line=line.name or line.display_name))
            return

        moves = self.env["account.move"].with_company(company).create(vals_list)
        if future_posting == "now":
            moves.write({"auto_post": "no"})
            moves._post(soft=False)
        else:
            moves._post(soft=True)
        self.write({"ledgerline_deferral_state": "generated"})
        dates = sorted({move.date for move in moves})
        self.message_post(body=self.env._(
            "%(count)s deferral entries created, from %(first)s to %(last)s.",
            count=len(moves), first=format_date(self.env, dates[0]), last=format_date(self.env, dates[-1])))
        for line in not_deferred:
            self.message_post(body=self.env._(
                "Line '%(line)s' was not deferred: its whole period falls in the invoice period.",
                line=line.name or line.display_name))

    @api.model
    def _ledgerline_cron_generate_deferrals(self):
        """Background generation of pending documents (§17.4.2, §17.8)."""
        cron = self.env.ref("ledgerline_deferral.ir_cron_ledgerline_deferral_generate", raise_if_not_found=False)
        while True:
            pending = self.search([
                ("ledgerline_deferral_state", "=", "pending"),
                ("state", "=", "posted"),
            ], order="id", limit=50)
            invoices = pending.try_lock_for_update()
            if not invoices:
                break
            for invoice in invoices:
                if invoice.ledgerline_deferral_state != "pending" or invoice.state != "posted":
                    continue
                try:
                    with self.env.cr.savepoint():
                        invoice._ledgerline_generate_deferrals()
                except Exception as error:  # noqa: BLE001 - one document must not stop the batch
                    invoice.write({"ledgerline_deferral_state": "failed"})
                    invoice.message_post(body=self.env._(
                        "Deferral entries could not be generated: %(error)s", error=str(error)))
                    invoice._ledgerline_deferral_schedule_activity(error)
            if cron and self.env.context.get("ir_cron_progress_id"):
                cron._commit_progress(len(invoices))
            if len(invoices) < 50:
                break

    def _ledgerline_deferral_schedule_activity(self, error):
        self.ensure_one()
        activity_type = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        if not activity_type:
            return
        user = self.create_uid or self.invoice_user_id or self.env.user
        self.env["mail.activity"].create({
            "res_model_id": self.env["ir.model"]._get_id("account.move"),
            "res_id": self.id,
            "activity_type_id": activity_type.id,
            "summary": self.env._("Fix the deferral of %(document)s", document=self._ledgerline_deferral_document_name()),
            "note": str(error),
            "user_id": user.id,
        })

    def _ledgerline_deferral_line_pair(self, company, line, amount, label, journal_analytic=False,
                                       deferral_account=None):
        """Two lines of a deferral entry for one invoice line.

        ``amount`` is applied to the original account; the deferral account gets
        the opposite. The original side keeps the analytic distribution and the
        partner of the invoice line (BR-DF-05).
        """
        config = company._ledgerline_deferral_get_config(line.ledgerline_deferral_kind)
        deferral_account = deferral_account or config["account_id"]
        common = {
            "name": label,
            "currency_id": company.currency_id.id,
            "ledgerline_deferral_source_line_id": line.id,
        }
        original = dict(common, account_id=line.account_id.id,
                        amount_currency=amount,
                        debit=amount if amount > 0 else 0.0,
                        credit=-amount if amount < 0 else 0.0,
                        partner_id=line.partner_id.id)
        if journal_analytic and line.analytic_distribution:
            original["analytic_distribution"] = line.analytic_distribution
        deferral = dict(common, account_id=deferral_account.id,
                        amount_currency=-amount,
                        debit=-amount if amount < 0 else 0.0,
                        credit=amount if amount > 0 else 0.0,
                        name=label)
        return [original, deferral]

    # ------------------------------------------------------------------ #
    # Unwind when the document is reset to draft or cancelled (F-DF-04)
    # ------------------------------------------------------------------ #
    def button_draft(self):
        invoices = self.filtered(lambda move: move.is_invoice(include_receipts=True))
        result = super().button_draft()
        invoices._ledgerline_deferral_unwind()
        return result

    def button_cancel(self):
        invoices = self.filtered(lambda move: move.is_invoice(include_receipts=True))
        result = super().button_cancel()
        invoices._ledgerline_deferral_unwind()
        return result

    def _ledgerline_deferral_unwind(self):
        for invoice in self:
            moves = invoice.ledgerline_deferral_move_ids.filtered(
                lambda move: move.ledgerline_deferral_role in ("origin", "recognition")
                and move.state != "cancel")
            if not moves and invoice.ledgerline_deferral_state not in ("generated", "pending", "failed"):
                continue
            initial = len(moves)
            reversed_moves = (moves.with_context(ledgerline_deferral_unwind=True)._unlink_or_reverse()
                              or self.env["account.move"])
            remaining = moves.exists()
            for move in remaining:
                if move.reversal_move_ids:
                    move.write({"ledgerline_deferral_role": "reversed"})
            document_kind = next(iter(invoice._ledgerline_deferral_lines_by_kind()), False)
            for move in reversed_moves:
                move.write({
                    "ledgerline_deferral_origin_move_id": invoice.id,
                    "ledgerline_deferral_role": "unwind",
                    "ledgerline_deferral_kind": move.ledgerline_deferral_kind or document_kind,
                })
            deleted = initial - len(remaining)
            cancelled = len(remaining.filtered(lambda move: move.state == "cancel"))
            invoice.write({"ledgerline_deferral_state": False})
            invoice.message_post(body=self.env._(
                "Deferral entries removed: %(deleted)s deleted, %(cancelled)s cancelled, %(reversed)s reversed.",
                deleted=deleted, cancelled=cancelled, reversed=len(reversed_moves)))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_ledgerline_deferral(self):
        if self.env.context.get("ledgerline_deferral_unwind"):
            return
        if any(move.ledgerline_deferral_role for move in self):
            move = self.filtered(lambda m: m.ledgerline_deferral_role)[:1]
            raise UserError(self.env._(
                "This entry is part of the deferral of %(document)s. Reset the document to draft to remove its deferral entries.",
                document=move.ledgerline_deferral_origin_move_id.display_name or move.display_name))
