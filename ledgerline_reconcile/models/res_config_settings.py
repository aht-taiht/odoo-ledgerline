# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

import pytz
from odoo import api, fields, models
from odoo.exceptions import AccessError


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ledgerline_automatch_batch_size = fields.Integer(
        related="company_id.ledgerline_automatch_batch_size", readonly=False)
    ledgerline_automatch_journal_ids = fields.Many2many(
        "account.journal", string="Auto-match journals",
        compute="_compute_ledgerline_automatch_journal_ids", inverse="_inverse_ledgerline_automatch_journal_ids",
        domain="[('company_id', '=', company_id), ('type', 'in', ('bank', 'cash', 'credit'))]",
    )
    ledgerline_automatch_hour = fields.Float(
        string="Daily auto-match at", compute="_compute_ledgerline_automatch_hour",
        inverse="_inverse_ledgerline_automatch_hour",
        help="Time of the nightly auto-match run (same for every company of the database).",
    )

    def _ledgerline_bank_journals(self):
        return self.env["account.journal"].search([
            ("company_id", "=", self.company_id.id), ("type", "in", ("bank", "cash", "credit")),
        ])

    @api.depends("company_id")
    def _compute_ledgerline_automatch_journal_ids(self):
        for settings in self:
            settings.ledgerline_automatch_journal_ids = settings._ledgerline_bank_journals().filtered(
                "ledgerline_automatch")

    def _inverse_ledgerline_automatch_journal_ids(self):
        for settings in self:
            journals = settings._ledgerline_bank_journals()
            (journals & settings.ledgerline_automatch_journal_ids).filtered(
                lambda j: not j.ledgerline_automatch).ledgerline_automatch = True
            (journals - settings.ledgerline_automatch_journal_ids).filtered(
                "ledgerline_automatch").ledgerline_automatch = False

    def _ledgerline_cron(self):
        # The schedule lives on ir.cron (system data); writing it is checked below.
        cron = self.env.ref("ledgerline_reconcile.ir_cron_ledgerline_automatch", raise_if_not_found=False)
        return cron.sudo()  # sudo: schedule of ir.cron, writing it is checked below

    def _compute_ledgerline_automatch_hour(self):
        cron = self._ledgerline_cron()
        tz = pytz.timezone(self.env.user.tz or "UTC")
        hour = 2.0
        if cron and cron.nextcall:
            local = pytz.utc.localize(cron.nextcall).astimezone(tz)
            hour = local.hour + local.minute / 60.0
        for settings in self:
            settings.ledgerline_automatch_hour = hour

    def _inverse_ledgerline_automatch_hour(self):
        cron = self._ledgerline_cron()
        if not cron:
            return
        for settings in self:
            tz = pytz.timezone(self.env.user.tz or "UTC")
            current = pytz.utc.localize(cron.nextcall).astimezone(tz) if cron.nextcall else datetime.datetime.now(tz)
            hours = int(settings.ledgerline_automatch_hour) % 24
            minutes = round((settings.ledgerline_automatch_hour % 1) * 60) % 60
            if (current.hour, current.minute) == (hours, minutes):
                continue
            if not self.env.user.has_group("base.group_system"):
                raise AccessError(self.env._("Only administrators can change the time of the nightly auto-match."))
            target = current.replace(hour=hours, minute=minutes, second=0, microsecond=0)
            if target < datetime.datetime.now(tz):
                target += datetime.timedelta(days=1)
            cron.nextcall = target.astimezone(pytz.utc).replace(tzinfo=None)
