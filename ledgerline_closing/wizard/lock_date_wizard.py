# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""S-12 Lock Dates (BC-8, `05` §2.3 / §3.6).

ADR-B3: this module adds no locking logic. Lock dates are the Community fields of
``res.company`` (``LOCK_DATE_FIELDS``); saving goes through ``res.company.write``,
so Community ``_validate_locks`` always runs. The pre-lock checks below only *read*
the ledger to explain beforehand what Community would refuse.
"""
import datetime

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain
from odoo.tools.misc import format_date

from odoo.addons.account.models.company import LOCK_DATE_FIELDS, SOFT_LOCK_DATE_FIELDS

# Display order of the five lock dates (S-12).
LOCK_FIELD_ORDER = [
    "sale_lock_date",
    "purchase_lock_date",
    "tax_lock_date",
    "fiscalyear_lock_date",
    "hard_lock_date",
]
assert set(LOCK_FIELD_ORDER) == set(LOCK_DATE_FIELDS)

LOCK_FIELD_SELECTION = [
    ("sale_lock_date", "Sales"),
    ("purchase_lock_date", "Purchases"),
    ("tax_lock_date", "Tax return"),
    ("fiscalyear_lock_date", "Global"),
    ("hard_lock_date", "Hard lock"),
]

MANAGER_GROUP = "account.group_account_manager"


def _json_domain(domain):
    """Domain as a JSON-serialisable prefix list (dates as ISO strings)."""
    def value(val):
        if isinstance(val, datetime.date):
            return fields.Date.to_string(val)
        if isinstance(val, (list, tuple)):
            return [value(v) for v in val]
        return val
    return [list(map(value, term)) if isinstance(term, (list, tuple)) else term for term in Domain(domain)]


def _check_manager(env):
    """BR-LK-01 / AC-G-LK-1: only accounting administrators change lock dates."""
    if not env.user.has_group(MANAGER_GROUP):
        raise AccessError(env._("Only accounting administrators can change lock dates or add lock exceptions."))


class LedgerlineLockDateWizard(models.TransientModel):
    _name = "ledgerline.lock.date.wizard"
    _description = "Lock Dates"

    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, ondelete="cascade",
        default=lambda self: self.env.company,
    )
    company_info = fields.Char(compute="_compute_company_info")
    is_manager = fields.Boolean(compute="_compute_is_manager")
    line_ids = fields.One2many(
        "ledgerline.lock.date.wizard.line", "wizard_id", string="Lock dates",
        default=lambda self: self._default_line_ids(),
    )
    check_ids = fields.One2many(
        "ledgerline.lock.check", "wizard_id", string="Pre-lock checks",
        compute="_compute_check_ids", store=True, readonly=True,
    )
    has_changes = fields.Boolean(compute="_compute_state_summary")
    blocking_summary = fields.Char(compute="_compute_state_summary")
    can_save = fields.Boolean(compute="_compute_state_summary")
    exception_ids = fields.Many2many(
        "account.lock_exception", string="Active exceptions", compute="_compute_exception_ids",
    )
    exception_count = fields.Integer(compute="_compute_exception_ids")

    # Confirmation dialog (BR-LK-03, BR-LK-04)
    has_move_back = fields.Boolean(compute="_compute_confirmation")
    move_back_summary = fields.Char(compute="_compute_confirmation")
    move_back_choice = fields.Selection(
        [
            ("exception", "Create a temporary exception instead (recommended)"),
            ("permanent", "Change the lock date permanently"),
        ],
        default="exception",
    )
    move_back_reason = fields.Char(string="Reason")
    has_hard_change = fields.Boolean(compute="_compute_confirmation")
    hard_lock_expected = fields.Char(compute="_compute_confirmation")
    hard_lock_warning = fields.Char(compute="_compute_confirmation")
    hard_lock_confirmation = fields.Char(string="Type the date to confirm")
    hard_lock_confirmed = fields.Boolean(compute="_compute_hard_lock_confirmed")

    # ------------------------------------------------------------------
    # Defaults and computes
    # ------------------------------------------------------------------
    @api.model
    def _default_line_ids(self):
        return [
            Command.create({"lock_field": field, "sequence": sequence})
            for sequence, field in enumerate(LOCK_FIELD_ORDER, start=1)
        ]

    @api.depends("company_id")
    def _compute_company_info(self):
        for wizard in self:
            company = wizard.company_id
            month = dict(company._fields["fiscalyear_last_month"]._description_selection(self.env)).get(
                company.fiscalyear_last_month, "")
            wizard.company_info = self.env._(
                "%(company)s · fiscal year ends %(month)s %(day)s",
                company=company.name, month=month, day=company.fiscalyear_last_day,
            )

    def _compute_display_name(self):
        for wizard in self:
            wizard.display_name = self.env._("Lock Dates")

    @api.depends_context("uid")
    def _compute_is_manager(self):
        is_manager = self.env.user.has_group(MANAGER_GROUP)
        for wizard in self:
            wizard.is_manager = is_manager

    @api.depends("company_id", "line_ids.new_date")
    def _compute_check_ids(self):
        for wizard in self:
            wizard.check_ids = [Command.clear()] + [
                Command.create(vals) for vals in wizard._ledgerline_prepare_checks()
            ]

    @api.depends("line_ids.new_date", "check_ids.severity")
    @api.depends_context("uid")
    def _compute_state_summary(self):
        for wizard in self:
            changed = wizard.line_ids.filtered("is_changed")
            blocking = wizard.check_ids.filtered(lambda c: c.severity == "block")
            wizard.has_changes = bool(changed)
            if blocking:
                fixes = "; ".join(blocking.mapped("fix_hint"))
                wizard.blocking_summary = self.env._(
                    "%(count)s blocking check: %(fixes)s to save.", count=len(blocking), fixes=fixes,
                ) if len(blocking) == 1 else self.env._(
                    "%(count)s blocking checks: %(fixes)s to save.", count=len(blocking), fixes=fixes,
                )
            else:
                wizard.blocking_summary = False
            wizard.can_save = bool(changed) and not blocking and wizard.is_manager

    @api.depends("company_id")
    def _compute_exception_ids(self):
        Exception_ = self.env["account.lock_exception"]
        for wizard in self:
            company = wizard.company_id
            wizard.exception_ids = Exception_.search(
                Exception_._get_active_exceptions_domain(company, SOFT_LOCK_DATE_FIELDS),
                order="end_datetime asc, id desc",
            )
            wizard.exception_count = Exception_.with_context(active_test=False).search_count(
                [("company_id", "=", company.id)],
            )

    @api.depends("line_ids.new_date")
    def _compute_confirmation(self):
        for wizard in self:
            back = wizard.line_ids.filtered("is_move_back")
            hard = wizard.line_ids.filtered(lambda line: line.is_hard and line.is_changed)
            wizard.has_move_back = bool(back)
            wizard.move_back_summary = "\n".join(
                self.env._(
                    "Moving the %(lock)s lock date back to %(new)s reopens the period up to %(current)s for everyone.",
                    lock=line.lock_label,
                    new=format_date(self.env, line.new_date),
                    current=format_date(self.env, line.current_date),
                )
                for line in back
            ) or False
            wizard.has_hard_change = bool(hard)
            if hard:
                hard_date = format_date(self.env, hard.new_date)
                wizard.hard_lock_expected = hard_date
                wizard.hard_lock_warning = self.env._(
                    "Entries dated on or before %(date)s can never be created, changed or deleted, "
                    "and this date can never be moved back.",
                    date=hard_date,
                )
            else:
                wizard.hard_lock_expected = False
                wizard.hard_lock_warning = False

    @api.depends("hard_lock_confirmation", "line_ids.new_date")
    def _compute_hard_lock_confirmed(self):
        for wizard in self:
            hard = wizard.line_ids.filtered(lambda line: line.is_hard and line.is_changed)
            typed = "".join((wizard.hard_lock_confirmation or "").split())
            wizard.hard_lock_confirmed = bool(hard) and typed in {
                "".join(format_date(self.env, hard.new_date).split()),
                hard.new_date.isoformat(),
            }

    # ------------------------------------------------------------------
    # Pre-lock checks (BR-LK-05) — read only
    # ------------------------------------------------------------------
    def _ledgerline_count(self, model, domain):
        return self.env[model].search_count(domain)

    def _ledgerline_check(self, line_or_field, kind, severity, count, message, short=False, fix=False,
                          model=False, domain=False, name=False):
        return {
            "lock_field": line_or_field,
            "kind": kind,
            "severity": severity,
            "count": count,
            "message": message,
            "short_message": short,
            "fix_hint": fix,
            "action_model": model if count else False,
            "action_domain": _json_domain(domain) if (count and domain is not None) else False,
            "action_name": name,
        }

    def _ledgerline_prepare_checks(self):
        """Return the values of the pre-lock checks for the dates being entered.

        Mirrors what Community ``res.company._validate_locks`` refuses (severity
        ``block``) and adds the warnings of BR-LK-05 (drafts, entries to review).
        Counts use the current user's access rights (AC-33.1).
        """
        self.ensure_one()
        env = self.env
        _ = env._
        company = self.company_id
        lines = {line.lock_field: line for line in self.line_ids}
        checks = []

        def fmt(day):
            return format_date(env, day)

        # Hard lock cannot be moved back (Community: "must be posterior (or equal)").
        hard = lines.get("hard_lock_date")
        if hard and hard.new_date and hard.current_date and hard.new_date < hard.current_date:
            checks.append(self._ledgerline_check(
                "hard_lock_date", "hard_back", "block", 1,
                _("The hard lock date cannot be moved back before %(date)s.", date=fmt(hard.current_date)),
                short=_("Cannot be moved back"),
                fix=_("set the Hard lock date to %(date)s or later", date=fmt(hard.current_date)),
            ))

        draft = Domain("company_id", "child_of", company.id) & Domain("state", "=", "draft")
        journal_checks = {
            "sale_lock_date": (
                Domain("journal_id.type", "=", "sale"),
                _("draft customer invoices or credit notes"), _("Sales"),
            ),
            "purchase_lock_date": (
                Domain("journal_id.type", "=", "purchase"),
                _("draft vendor bills or refunds"), _("Purchases"),
            ),
            "tax_lock_date": (
                Domain("line_ids.tax_line_id", "!=", False) | Domain("line_ids.tax_ids", "!=", False),
                _("draft entries with taxes"), _("Tax return"),
            ),
            "fiscalyear_lock_date": (Domain.TRUE, _("draft entries"), _("Global")),
        }
        for field in LOCK_FIELD_ORDER:
            line = lines.get(field)
            if not line or not line.is_advancing:
                continue
            day = line.new_date
            if field in journal_checks:
                extra, what, lock = journal_checks[field]
                domain = draft & Domain("date", "<=", day) & extra
                count = self._ledgerline_count("account.move", domain)
                checks.append(self._ledgerline_check(
                    field, "draft", "warn" if count else "ok", count,
                    _("%(count)s %(what)s on or before %(date)s (%(lock)s) — locking is allowed",
                      count=count, what=what, date=fmt(day), lock=lock) if count else
                    _("No %(what)s on or before %(date)s (%(lock)s)", what=what, date=fmt(day), lock=lock),
                    model="account.move", domain=domain, name=_("Draft entries"),
                ))
            else:  # hard lock: Community refuses drafts in the hard-locked period
                domain = draft & Domain("date", "<=", day)
                count = self._ledgerline_count("account.move", domain)
                checks.append(self._ledgerline_check(
                    field, "draft", "block" if count else "ok", count,
                    _("%(count)s draft entries on or before %(date)s — blocks the Hard lock",
                      count=count, date=fmt(day)) if count else
                    _("No draft entries on or before %(date)s (Hard lock)", date=fmt(day)),
                    short=_("Blocked: %(count)s drafts", count=count),
                    fix=_("post or delete %(count)s draft entries, or clear the Hard lock date", count=count),
                    model="account.move", domain=domain, name=_("Draft entries"),
                ))

        # Unreconciled bank transactions up to max(Global, Hard) of the values written,
        # exactly as Community computes `fiscal_lock_date`.
        fiscal = [
            lines[field] for field in ("fiscalyear_lock_date", "hard_lock_date")
            if lines.get(field) and lines[field].is_changed
        ]
        if fiscal:
            line = max(fiscal, key=lambda line: line.new_date)
            day = line.new_date
            domain = company._get_unreconciled_statement_lines_domain(day)
            count = self._ledgerline_count("account.bank.statement.line", domain)
            checks.append(self._ledgerline_check(
                line.lock_field, "unreconciled_bank", "block" if count else "ok", count,
                _("%(count)s bank transactions not reconciled on or before %(date)s — blocks the %(lock)s lock",
                  count=count, date=fmt(day), lock=line.lock_label) if count else
                _("All bank transactions on or before %(date)s are reconciled", date=fmt(day)),
                short=_("Blocked: %(count)s unreconciled", count=count),
                fix=_("reconcile or delete %(count)s bank transactions, or clear the %(lock)s date",
                      count=count, lock=line.lock_label),
                model="account.bank.statement.line", domain=domain, name=_("Unreconciled Transactions"),
            ))
            advancing = [line for line in fiscal if line.is_advancing]
            if advancing:
                day = max(line.new_date for line in advancing)
                domain = (
                    Domain("company_id", "child_of", company.id)
                    & Domain("state", "=", "posted")
                    & Domain("review_state", "in", ("todo", "anomaly"))
                    & Domain("date", "<=", day)
                )
                count = self._ledgerline_count("account.move", domain)
                checks.append(self._ledgerline_check(
                    line.lock_field, "to_review", "warn" if count else "ok", count,
                    _("%(count)s entries marked To Review on or before %(date)s — locking is allowed",
                      count=count, date=fmt(day)) if count else
                    _("No entries to review on or before %(date)s", date=fmt(day)),
                    model="account.move", domain=domain, name=_("Entries to Review"),
                ))

        severity_rank = {"block": 0, "warn": 1, "ok": 2}
        checks.sort(key=lambda c: (severity_rank[c["severity"]], LOCK_FIELD_ORDER.index(c["lock_field"])))
        for sequence, check in enumerate(checks, start=1):
            check["sequence"] = sequence
            if check["severity"] != "block":
                check["short_message"] = False
                check["fix_hint"] = False
        return checks

    def _ledgerline_refresh_checks(self):
        """Recompute the checks from the database (the ledger may have changed meanwhile)."""
        for wizard in self:
            wizard._compute_check_ids()
        self.invalidate_recordset(["blocking_summary", "can_save", "has_changes"])
        self.line_ids.invalidate_recordset(["blocking_message"])

    def web_read(self, specification):
        # Read/write on purpose (see `_readonly` below): coming back to the screen (breadcrumb, after
        # Revoke, after fixing drafts) must show fresh checks, which are stored rows.
        self._ledgerline_refresh_checks()
        return super().web_read(specification)

    # The web client picks a read-only cursor from the first `_readonly` flag found in the MRO.
    web_read._readonly = False

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    @api.model
    def action_open_lock_dates(self, target="current"):
        """Entry point of the menu (server action): open S-12 on a fresh saved wizard."""
        wizard = self.create({})
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Lock Dates"),
            "res_model": self._name,
            "res_id": wizard.id,
            "view_mode": "form",
            "views": [(self.env.ref("ledgerline_closing.ledgerline_lock_date_wizard_view_form").id, "form")],
            "target": target,
        }

    def _ledgerline_lock_dates_action(self):
        return self.env["ledgerline.lock.date.wizard"].action_open_lock_dates(target="main")

    def _ledgerline_validate_before_save(self):
        self.ensure_one()
        _check_manager(self.env)
        self._ledgerline_refresh_checks()
        if not self.has_changes:
            raise UserError(self.env._("Enter a new date for at least one lock before saving."))
        if self.blocking_summary:
            raise UserError(self.blocking_summary)

    def action_save(self):
        """Save button of S-12: validate, ask confirmation when needed, then write atomically."""
        self._ledgerline_validate_before_save()
        if self.has_move_back or self.has_hard_change:
            if self.has_hard_change:
                title = self.env._("Set the hard lock date to %(date)s?", date=self.hard_lock_expected)
            else:
                back = self.line_ids.filtered("is_move_back")
                title = self.env._("Move the %(lock)s lock date back?", lock=back[0].lock_label) if len(back) == 1 \
                    else self.env._("Move lock dates back?")
            self.write({"hard_lock_confirmation": False, "move_back_reason": False, "move_back_choice": "exception"})
            return {
                "type": "ir.actions.act_window",
                "name": title,
                "res_model": self._name,
                "res_id": self.id,
                "view_mode": "form",
                "views": [(self.env.ref("ledgerline_closing.ledgerline_lock_date_wizard_view_form_confirm").id, "form")],
                "target": "new",
                "context": {"dialog_size": "medium"},
            }
        return self._ledgerline_apply()

    def action_confirm(self):
        """Continue button of the confirmation dialog."""
        self._ledgerline_validate_before_save()
        if self.has_move_back and self.move_back_choice == "exception":
            line = self.line_ids.filtered("is_move_back")[:1]
            return line.action_add_exception(lock_date=line.new_date)
        if self.has_move_back and not (self.move_back_reason or "").strip():
            raise UserError(self.env._("Enter a reason for moving the lock date back. It is kept in the company history."))
        if self.has_hard_change and not self.hard_lock_confirmed:
            raise UserError(self.env._(
                "Type %(date)s exactly to confirm the hard lock date.", date=self.hard_lock_expected))
        return self._ledgerline_apply()

    def _ledgerline_apply(self):
        self.ensure_one()
        changed = self.line_ids.filtered("is_changed")
        vals = {line.lock_field: line.new_date for line in changed}
        company = self.company_id
        # Writing res.company requires Settings rights (base.group_erp_manager), while lock
        # dates belong to accounting administrators — checked in _check_manager above
        # (ADR-T18). Community `res.company.write` still runs `_validate_locks` (BR-LK-02)
        # and recreates the active exceptions; one write = all dates or none (Q-UX-10).
        company.sudo().write(vals)  # sudo: res.company needs Settings rights
        back = changed.filtered("is_move_back")
        if back:
            items = Markup("").join(
                Markup("<li>%s</li>") % self.env._(
                    "%(lock)s: %(old)s → %(new)s", lock=line.lock_label,
                    old=format_date(self.env, line.current_date), new=format_date(self.env, line.new_date))
                for line in back
            )
            body = Markup("<p>%s</p><ul>%s</ul><p>%s</p>") % (
                self.env._("Lock date moved back permanently:"),
                items,
                self.env._("Reason: %(reason)s", reason=self.move_back_reason.strip()),
            )
            # The author stays the current user.
            company.sudo().message_post(  # sudo: same reason as the write above
                body=body, message_type="comment", subtype_xmlid="mail.mt_note")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("Lock dates saved."),
                "next": self._ledgerline_lock_dates_action(),
            },
        }

    def action_open_exceptions(self):
        return self.env["ir.actions.act_window"]._for_xml_id("ledgerline_closing.ledgerline_lock_exception_action")


class LedgerlineLockDateWizardLine(models.TransientModel):
    _name = "ledgerline.lock.date.wizard.line"
    _description = "Lock Date"
    _order = "sequence, id"

    wizard_id = fields.Many2one("ledgerline.lock.date.wizard", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="wizard_id.company_id")
    sequence = fields.Integer(default=10)
    lock_field = fields.Selection(LOCK_FIELD_SELECTION, string="Lock", required=True)
    lock_label = fields.Char(compute="_compute_labels")
    description = fields.Char(compute="_compute_labels")
    is_hard = fields.Boolean(compute="_compute_labels")
    current_date = fields.Date(string="Current", compute="_compute_current_date")
    new_date = fields.Date(string="New date")
    is_changed = fields.Boolean(compute="_compute_change_flags")
    is_advancing = fields.Boolean(compute="_compute_change_flags")
    is_move_back = fields.Boolean(compute="_compute_change_flags")
    last_changed = fields.Char(string="Last changed", compute="_compute_last_changed")
    active_exception_count = fields.Integer(compute="_compute_exceptions")
    exception_label = fields.Char(string="Exceptions", compute="_compute_exceptions")
    blocking_message = fields.Char(compute="_compute_blocking_message")

    @api.depends("lock_field")
    def _compute_labels(self):
        _ = self.env._
        descriptions = {
            "sale_lock_date": _("Customer invoices and credit notes"),
            "purchase_lock_date": _("Vendor bills and refunds"),
            "tax_lock_date": _("Entries with taxes"),
            "fiscalyear_lock_date": _("All entries, for everyone"),
            "hard_lock_date": _("Irreversible: can never be removed or moved back. No exceptions."),
        }
        labels = dict(self._fields["lock_field"]._description_selection(self.env))
        for line in self:
            line.lock_label = labels.get(line.lock_field, "")
            line.description = descriptions.get(line.lock_field, "")
            line.is_hard = line.lock_field == "hard_lock_date"

    @api.depends("lock_field", "wizard_id.company_id")
    def _compute_current_date(self):
        for line in self:
            company = line.wizard_id.company_id
            line.current_date = company[line.lock_field] if company and line.lock_field else False

    @api.depends("new_date", "current_date")
    def _compute_change_flags(self):
        for line in self:
            new, current = line.new_date, line.current_date
            line.is_changed = bool(new) and new != current
            line.is_advancing = bool(new) and (not current or new > current)
            line.is_move_back = bool(new) and bool(current) and new < current and not line.is_hard

    def _ledgerline_tracking_labels(self, field_name):
        """Labels of a tracked company field in every installed language.

        Since Odoo 20, tracking values are rendered into the chatter message body
        (structured values need the optional ``mail_tracking`` module), so the last
        change is found by the field label written in the tracking line.
        """
        field = self.env["ir.model.fields"]._get("res.company", field_name)
        labels = {field.field_description}
        for code, _name in self.env["res.lang"].get_installed():
            labels.add(field.with_context(lang=code).field_description)
        return {label for label in labels if label}

    @api.depends("lock_field", "wizard_id.company_id")
    def _compute_last_changed(self):
        # Read-only lookup of the author/date of the company's tracking messages (chatter of
        # res.company); only the author name and date are shown.
        Message = self.env["mail.message"].sudo()  # sudo: read-only lookup of the chatter
        cache = {}
        for line in self:
            company = line.wizard_id.company_id
            key = (company.id, line.lock_field)
            if key not in cache:
                cache[key] = False
                if company and line.lock_field:
                    domain = (
                        Domain("model", "=", "res.company")
                        & Domain("res_id", "=", company.id)
                        & Domain("body", "not ilike", "account.lock_exception")
                        & Domain.OR(Domain("body", "ilike", f"({label})")
                                    for label in line._ledgerline_tracking_labels(line.lock_field))
                    )
                    message = Message.search(domain, order="date desc, id desc", limit=1)
                    if message:
                        cache[key] = self.env._(
                            "%(author)s · %(date)s",
                            author=message.author_id.name or message.email_from or "",
                            date=format_date(self.env, message.date),
                        )
            line.last_changed = cache[key]

    @api.depends("lock_field", "wizard_id.exception_ids")
    def _compute_exceptions(self):
        for line in self:
            if line.is_hard:
                line.active_exception_count = 0
                line.exception_label = self.env._("Not allowed")
                continue
            field = line.lock_field
            count = len(line.wizard_id.exception_ids.filtered(lambda e, field=field: e.lock_date_field == field))
            line.active_exception_count = count
            line.exception_label = self.env._("%(count)s active", count=count) if count else self.env._("None")

    @api.depends("wizard_id.check_ids.severity", "lock_field")
    def _compute_blocking_message(self):
        for line in self:
            field = line.lock_field
            blocking = line.wizard_id.check_ids.filtered(
                lambda c, field=field: c.severity == "block" and c.lock_field == field)
            line.blocking_message = "; ".join(blocking.mapped("short_message")) or False

    def action_add_exception(self, lock_date=None):
        """Open S-13 prefilled with this lock (BR-LK-07)."""
        self.ensure_one()
        _check_manager(self.env)
        if self.is_hard:
            raise UserError(self.env._("The hard lock date does not allow exceptions."))
        context = {
            "default_lock_date_field": self.lock_field,
            "default_company_id": self.wizard_id.company_id.id,
            "dialog_size": "medium",
        }
        if lock_date:
            context["default_lock_date"] = fields.Date.to_string(lock_date)
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Add lock exception"),
            "res_model": "ledgerline.lock.exception.wizard",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": context,
        }


class LedgerlineLockCheck(models.TransientModel):
    _name = "ledgerline.lock.check"
    _description = "Pre-lock Check"
    _order = "sequence, id"

    wizard_id = fields.Many2one("ledgerline.lock.date.wizard", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    lock_field = fields.Selection(LOCK_FIELD_SELECTION, string="Lock", required=True)
    kind = fields.Selection(
        [
            ("draft", "Draft entries"),
            ("unreconciled_bank", "Unreconciled bank transactions"),
            ("to_review", "Entries to review"),
            ("hard_back", "Hard lock moved back"),
        ],
        required=True,
    )
    severity = fields.Selection(
        [("block", "Blocking"), ("warn", "Warning"), ("ok", "OK")], required=True,
    )
    count = fields.Integer()
    message = fields.Char()
    short_message = fields.Char()
    fix_hint = fields.Char()
    action_model = fields.Char()
    action_domain = fields.Json()
    action_name = fields.Char()

    def action_open(self):
        """Open the filtered list behind a check (BR-LK-05)."""
        self.ensure_one()
        if not self.action_model:
            return False
        action = {
            "type": "ir.actions.act_window",
            "name": self.action_name or self.message,
            "res_model": self.action_model,
            "domain": self.action_domain,
            "view_mode": "list,form",
            "views": [(False, "list"), (False, "form")],
            "context": {"create": False},
        }
        if self.action_model == "account.move":
            action["views"] = [
                (self.env.ref("account.view_move_tree_multi_edit").id, "list"),
                (self.env.ref("account.view_move_form").id, "form"),
            ]
            action["search_view_id"] = [self.env.ref("account.view_account_move_filter").id, "search"]
        return action
