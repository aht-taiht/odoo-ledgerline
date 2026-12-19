# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from __future__ import annotations

import datetime
import json
from copy import deepcopy

from odoo import Command, api, fields, models
from odoo.exceptions import UserError


class LedgerlineDeferralGenerateWizard(models.TransientModel):
    _name = "ledgerline.deferral.generate.wizard"
    _description = "Generate Period-end Deferral Entries"
    _check_company_auto = True

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company)
    kind = fields.Selection(
        [("expense", "Deferred Expense"), ("revenue", "Deferred Revenue")],
        required=True, default="expense")
    date = fields.Date(
        required=True, default=lambda self: fields.Date.context_today(self),
        string="Entry date")
    date_from = fields.Date()
    report_options = fields.Json()
    journal_id = fields.Many2one("account.journal", compute="_compute_config", check_company=True)
    deferral_account_id = fields.Many2one("account.account", compute="_compute_config", check_company=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    existing_batch_id = fields.Many2one(
        "ledgerline.deferral.batch", compute="_compute_existing_batch", string="Existing entry")
    replace_existing = fields.Boolean()
    lock_message = fields.Char(compute="_compute_preview")
    line_ids = fields.One2many(
        "ledgerline.deferral.generate.wizard.line", "wizard_id", compute="_compute_preview")
    amount_total = fields.Monetary(compute="_compute_preview", currency_field="currency_id")
    source_line_count = fields.Integer(compute="_compute_preview")
    move_data = fields.Json(compute="_compute_preview")
    preview_move_data = fields.Text(compute="_compute_preview")

    @api.depends("company_id", "kind")
    def _compute_config(self):
        for wizard in self:
            config = wizard.company_id._ledgerline_deferral_get_config(wizard.kind or "expense")
            wizard.journal_id = config["journal_id"]
            wizard.deferral_account_id = config["account_id"]

    @api.depends("company_id", "kind", "date")
    def _compute_existing_batch(self):
        for wizard in self:
            wizard.existing_batch_id = self.env["ledgerline.deferral.batch"].search([
                ("company_id", "=", wizard.company_id.id),
                ("kind", "=", wizard.kind),
                ("date", "=", wizard.date),
                ("state", "=", "active"),
            ], limit=1)

    # ------------------------------------------------------------------ #
    # Data
    # ------------------------------------------------------------------ #
    def _source_lines(self):
        self.ensure_one()
        company = self.company_id
        if self.kind == "expense":
            group, move_types = "expense", ("in_invoice", "in_refund", "in_receipt")
        else:
            group, move_types = "income", ("out_invoice", "out_refund", "out_receipt")
        domain = [
            ("company_id", "=", company.id),
            ("parent_state", "=", "posted"),
            ("display_type", "not in", ("line_section", "line_subsection", "line_note")),
            ("ledgerline_deferral_start_date", "!=", False),
            ("account_id.internal_group", "=", group),
            ("move_id.move_type", "in", list(move_types)),
            ("date", "<=", self.date),
        ]
        lines = self.env["account.move.line"].search(domain)
        return lines.filtered(
            lambda line: line.move_id.ledgerline_deferral_state not in ("generated", "pending"))

    def _groups(self):
        """Deferred parts still to post at ``date``, grouped by account and analytic."""
        self.ensure_one()
        config = self.company_id._ledgerline_deferral_get_config(self.kind)
        groups = {}
        for line in self._source_lines():
            schedule = line._ledgerline_deferral_schedule(config)
            later = sum(amount for day, amount in schedule if day > self.date)
            if not line.company_id.currency_id.is_zero(later):
                analytic = line.analytic_distribution or False
                key = (line.account_id.id, json.dumps(analytic, sort_keys=True) if analytic else False)
                entry = groups.setdefault(key, {
                    "account_id": line.account_id,
                    "analytic_distribution": analytic,
                    "amount": 0.0,
                    "source_line_count": 0,
                })
                entry["amount"] += later
                entry["source_line_count"] += 1
        return [groups[key] for key in sorted(groups, key=lambda value: (value[0], str(value[1])))]

    def _move_vals(self, groups):
        self.ensure_one()
        config = self.company_id._ledgerline_deferral_get_config(self.kind)
        if not config["journal_id"] or not config["account_id"]:
            raise UserError(self.env._(
                "Set the deferred %(kind)s account and journal in Settings first.", kind=self.kind))
        label = self.env._("Deferral at %(date)s", date=self.date)
        line_values = []
        for group in groups:
            amount = group["amount"]
            original = {
                "account_id": group["account_id"].id,
                "name": label,
                "debit": -amount if amount < 0 else 0.0,
                "credit": amount if amount > 0 else 0.0,
                "amount_currency": -amount,
                "currency_id": self.company_id.currency_id.id,
                "analytic_distribution": group["analytic_distribution"] or False,
            }
            deferral = {
                "account_id": config["account_id"].id,
                "name": label,
                "debit": amount if amount > 0 else 0.0,
                "credit": -amount if amount < 0 else 0.0,
                "amount_currency": amount,
                "currency_id": self.company_id.currency_id.id,
            }
            line_values.append([0, 0, original])
            line_values.append([0, 0, deferral])
        return {
            "move_type": "entry",
            "journal_id": config["journal_id"].id,
            "company_id": self.company_id.id,
            "date": self.date,
            "ref": self.env._("Deferral at %(date)s", date=self.date),
            "line_ids": line_values,
        }

    def _reversal_vals(self, move_vals):
        values = deepcopy(move_vals)
        values.update({
            "date": self.date + datetime.timedelta(days=1),
            "ref": self.env._("Reversal of deferral at %(date)s", date=self.date),
            "line_ids": [],
        })
        for command in move_vals["line_ids"]:
            line = command[2]
            values["line_ids"].append([0, 0, dict(
                line,
                debit=line["credit"],
                credit=line["debit"],
                amount_currency=-line["amount_currency"],
            )])
        return values

    @api.depends("company_id", "kind", "date", "date_from", "journal_id", "deferral_account_id")
    def _compute_preview(self):
        for wizard in self:
            groups = wizard._groups()
            wizard.line_ids = [Command.create({
                "account_id": group["account_id"].id,
                "analytic_distribution": group["analytic_distribution"] or False,
                "amount": group["amount"],
                "source_line_count": group["source_line_count"],
            }) for group in groups]
            wizard.amount_total = sum(group["amount"] for group in groups)
            wizard.source_line_count = sum(group["source_line_count"] for group in groups)
            lock = ""
            if wizard.date and wizard.journal_id:
                lock = wizard.company_id._ledgerline_deferral_check_lock(wizard.journal_id, [wizard.date])
            wizard.lock_message = lock
            if groups and wizard.journal_id and wizard.deferral_account_id:
                move_vals = wizard._move_vals(groups)
                reversal_vals = wizard._reversal_vals(move_vals)
                wizard.move_data = json.loads(json.dumps([move_vals, reversal_vals], default=str))
                preview_vals = [
                    self.env["account.move"]._move_dict_to_preview_vals(
                        deepcopy(values), wizard.company_id.currency_id)
                    for values in (move_vals, reversal_vals)
                ]
                wizard.preview_move_data = json.dumps({
                    "groups_vals": preview_vals,
                    "options": {
                        "discarded_number": False,
                        "columns": [
                            {"field": "account_id", "label": self.env._("Account")},
                            {"field": "name", "label": self.env._("Label")},
                            {"field": "debit", "label": self.env._("Debit"),
                             "class": "text-end text-nowrap"},
                            {"field": "credit", "label": self.env._("Credit"),
                             "class": "text-end text-nowrap"},
                        ],
                    },
                })
            else:
                wizard.move_data = []
                wizard.preview_move_data = json.dumps({"groups_vals": [], "options": {"columns": []}})

    # ------------------------------------------------------------------ #
    # Action
    # ------------------------------------------------------------------ #
    def action_generate(self):
        self.ensure_one()
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Only an Accounting Administrator can generate period-end entries."))
        if self.lock_message:
            raise UserError(self.lock_message)
        groups = self._groups()
        if not groups:
            raise UserError(self.env._("No deferred lines to post for this date."))
        batch = self.existing_batch_id
        if batch and not self.replace_existing:
            raise UserError(self.env._(
                "An entry already exists for %(date)s. Tick 'Replace the existing entry' to replace it.",
                date=self.date))
        if batch:
            old_moves = batch.move_id | batch.reversal_move_id
            batch.write({"state": "replaced", "move_id": False, "reversal_move_id": False})
            old_moves.with_context(ledgerline_deferral_unwind=True)._unlink_or_reverse()
        batch = self.env["ledgerline.deferral.batch"].create({
            "company_id": self.company_id.id,
            "kind": self.kind,
            "date": self.date,
            "date_from": self.date_from,
            "amount_total": sum(group["amount"] for group in groups),
            "source_line_count": sum(group["source_line_count"] for group in groups),
        })
        move_vals = self._move_vals(groups)
        move_vals.update({
            "ledgerline_deferral_role": "period",
            "ledgerline_deferral_kind": self.kind,
            "ledgerline_deferral_batch_id": batch.id,
        })
        move = self.env["account.move"].with_company(self.company_id).create(move_vals)
        reversal = move._reverse_moves([{
            "date": self.date + datetime.timedelta(days=1),
            "ref": self.env._("Reversal of deferral at %(date)s", date=self.date),
            "ledgerline_deferral_role": "period_reversal",
            "ledgerline_deferral_kind": self.kind,
            "ledgerline_deferral_batch_id": batch.id,
        }], cancel=False)
        if self.company_id.ledgerline_deferral_future_posting == "now":
            (move | reversal).write({"auto_post": "no"})
            (move | reversal)._post(soft=False)
        else:
            (move | reversal)._post(soft=True)
        batch.write({"move_id": move.id, "reversal_move_id": reversal.id})
        return {"type": "ir.actions.act_window_close"}


class LedgerlineDeferralGenerateWizardLine(models.TransientModel):
    _name = "ledgerline.deferral.generate.wizard.line"
    _description = "Period-end Deferral Preview Line"

    wizard_id = fields.Many2one(
        "ledgerline.deferral.generate.wizard", required=True, ondelete="cascade")
    account_id = fields.Many2one("account.account", readonly=True)
    analytic_distribution = fields.Json(readonly=True)
    amount = fields.Monetary(currency_field="currency_id", readonly=True)
    currency_id = fields.Many2one(related="wizard_id.currency_id")
    source_line_count = fields.Integer(readonly=True)
