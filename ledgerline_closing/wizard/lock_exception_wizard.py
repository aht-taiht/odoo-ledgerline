# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""S-13 Add Lock Exception (BR-LK-07, BR-NT-03).

Creates a Community ``account.lock_exception``; the reason is mandatory here.
"""
import datetime

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date, format_datetime

from .lock_date_wizard import _check_manager

SOFT_LOCK_SELECTION = [
    ("sale_lock_date", "Sales"),
    ("purchase_lock_date", "Purchases"),
    ("tax_lock_date", "Tax return"),
    ("fiscalyear_lock_date", "Global"),
]

DURATIONS = {
    "1h": datetime.timedelta(hours=1),
    "1d": datetime.timedelta(days=1),
    "1w": datetime.timedelta(weeks=1),
}


class LedgerlineLockExceptionWizard(models.TransientModel):
    _name = "ledgerline.lock.exception.wizard"
    _description = "Add Lock Exception"

    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, ondelete="cascade",
        default=lambda self: self.env.company,
    )
    lock_date_field = fields.Selection(
        SOFT_LOCK_SELECTION, string="Lock", required=True, default="fiscalyear_lock_date",
    )
    company_lock_date = fields.Date(string="Current lock", compute="_compute_company_lock_date")
    lock_date = fields.Date(
        string="Temporary date", compute="_compute_lock_date", store=True, readonly=False, required=True,
        help="The person can work on entries dated after this date. It must be before the current lock date.",
    )
    applies_to = fields.Selection(
        [("user", "A specific user"), ("me", "Me"), ("everyone", "Everyone")],
        string="Applies to", required=True, default="user",
    )
    user_id = fields.Many2one(
        "res.users", string="User", ondelete="cascade",
        domain="[('share', '=', False), ('company_ids', 'in', company_id)]",
    )
    duration = fields.Selection(
        [("1h", "1 hour"), ("1d", "1 day"), ("1w", "1 week"), ("until", "Until"), ("none", "No end")],
        required=True, default="1d",
    )
    end_datetime = fields.Datetime(string="Until")
    reason = fields.Char(required=True, help="Why the period is reopened. It stays in the audit trail.")
    summary = fields.Char(compute="_compute_summary")
    warning = fields.Char(compute="_compute_summary")

    @api.depends("company_id", "lock_date_field")
    def _compute_company_lock_date(self):
        for wizard in self:
            wizard.company_lock_date = wizard.company_id[wizard.lock_date_field] if wizard.lock_date_field else False

    @api.depends("company_lock_date")
    def _compute_lock_date(self):
        for wizard in self:
            current = wizard.company_lock_date
            # Default: reopen the last month before the current lock date.
            wizard.lock_date = current.replace(day=1) - datetime.timedelta(days=1) if current else False

    def _ledgerline_target_user(self):
        self.ensure_one()
        if self.applies_to == "me":
            return self.env.user
        if self.applies_to == "user":
            return self.user_id
        return self.env["res.users"]

    def _ledgerline_end_datetime(self, now=None):
        self.ensure_one()
        now = now or fields.Datetime.now()
        if self.duration in DURATIONS:
            return now + DURATIONS[self.duration]
        if self.duration == "until":
            return self.end_datetime
        return False

    def _ledgerline_entry_labels(self):
        _ = self.env._
        return {
            "sale_lock_date": _("Sales entries"),
            "purchase_lock_date": _("Purchases entries"),
            "tax_lock_date": _("entries with taxes"),
            "fiscalyear_lock_date": _("entries"),
        }

    @api.depends("lock_date_field", "lock_date", "applies_to", "user_id", "duration", "end_datetime",
                 "company_lock_date")
    def _compute_summary(self):
        _ = self.env._
        what = self._ledgerline_entry_labels()
        for wizard in self:
            wizard.summary = False
            wizard.warning = False
            if not (wizard.lock_date_field and wizard.lock_date):
                continue
            if wizard.applies_to == "everyone":
                who = _("Everyone")
            elif wizard.applies_to == "me":
                who = _("You")
            else:
                who = wizard.user_id.name or _("The selected user")
            end = wizard._ledgerline_end_datetime()
            until = _("until %(end)s", end=format_datetime(self.env, end, dt_format="short")) if end \
                else _("with no end date")
            wizard.summary = _(
                "%(who)s can post %(what)s dated after %(date)s %(until)s.",
                who=who, what=what[wizard.lock_date_field],
                date=format_date(self.env, wizard.lock_date), until=until,
            )
            # Other locks still apply (Community takes the max of the applicable locks).
            company = wizard.company_id
            others = [("hard_lock_date", company.hard_lock_date)]
            if wizard.lock_date_field != "fiscalyear_lock_date":
                others.append(("fiscalyear_lock_date", company.fiscalyear_lock_date))
            still = [(field, day) for field, day in others if day and day > wizard.lock_date]
            if still:
                labels = {"hard_lock_date": _("hard lock"), "fiscalyear_lock_date": _("Global lock")}
                field, day = max(still, key=lambda item: item[1])
                wizard.warning = _(
                    "The %(lock)s date (%(date)s) still applies: entries up to that date stay locked.",
                    lock=labels[field], date=format_date(self.env, day),
                )

    @api.constrains("lock_date", "lock_date_field", "company_id")
    def _check_lock_date(self):
        for wizard in self:
            current = wizard.company_lock_date
            label = dict(self._fields["lock_date_field"]._description_selection(self.env))[wizard.lock_date_field]
            if not current:
                raise ValidationError(self.env._(
                    "The %(lock)s lock date is not set, so there is nothing to make an exception for.", lock=label))
            if wizard.lock_date and wizard.lock_date >= current:
                raise ValidationError(self.env._(
                    "The temporary date must be before the current %(lock)s lock date (%(date)s).",
                    lock=label, date=format_date(self.env, current)))

    def action_create(self):
        """Create the Community exception (BR-LK-07) and notify the user (BR-NT-03)."""
        self.ensure_one()
        _check_manager(self.env)
        reason = (self.reason or "").strip()
        if not reason:
            raise UserError(self.env._("Enter a reason: it stays in the audit trail of the exception."))
        if self.applies_to == "user" and not self.user_id:
            raise UserError(self.env._("Choose the user who can work in the locked period."))
        end = self._ledgerline_end_datetime()
        if self.duration == "until" and not end:
            raise UserError(self.env._("Enter the date and time when the exception ends."))
        if end and end <= fields.Datetime.now():
            raise UserError(self.env._("The end of the exception must be in the future."))
        user = self._ledgerline_target_user()
        # No sudo: Community grants create on account.lock_exception to accounting administrators.
        exception = self.env["account.lock_exception"].create({
            "company_id": self.company_id.id,
            "lock_date_field": self.lock_date_field,
            "lock_date": self.lock_date,
            "user_id": user.id,
            "end_datetime": end,
            "reason": reason,
        })
        self._ledgerline_notify(exception)
        action = self.env["ledgerline.lock.date.wizard"]._ledgerline_lock_dates_action()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"type": "success", "message": self.env._("Lock exception created."), "next": action},
        }

    def _ledgerline_notify(self, exception):
        """Inbox message to the user who receives the exception (BR-NT-03).

        Sent here rather than in ``account.lock_exception.create``: Community recreates
        active exceptions whenever a lock date changes, which would notify again.
        """
        user = exception.user_id
        if not user or user == self.env.user:
            return
        what = self.with_context(lang=user.lang)._ledgerline_entry_labels()
        until = format_datetime(self.env, exception.end_datetime, tz=user.tz, dt_format="short") \
            if exception.end_datetime else self.env._("no end date")
        body = Markup("<p>%s</p>") % self.env._(
            "%(granter)s gave you access to %(what)s dated after %(date)s until %(until)s. Reason: %(reason)s",
            granter=self.env.user.name, what=what[exception.lock_date_field],
            date=format_date(self.env, exception.lock_date), until=until, reason=exception.reason,
        )
        self.env["mail.thread"].message_notify(
            partner_ids=user.partner_id.ids,
            subject=self.env._("Lock exception granted"),
            body=body,
            model="res.company",
            res_id=exception.company_id.id,
        )
