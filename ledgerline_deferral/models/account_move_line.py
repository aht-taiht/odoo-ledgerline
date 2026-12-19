# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import calendar

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services.schedule import compute_schedule


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    ledgerline_deferral_start_date = fields.Date(
        string="Start Date", copy=True, index="btree_not_null",
        help="First day covered by this line. Set an end date to spread the amount over the periods in between.")
    ledgerline_deferral_end_date = fields.Date(
        string="End Date", copy=True,
        help="Last day covered by this line.")
    ledgerline_deferral_source_line_id = fields.Many2one(
        "account.move.line", string="Deferred Source Line", copy=False, readonly=True,
        index="btree_not_null", ondelete="set null",
        help="Invoice line whose schedule produced this deferral entry line.")
    ledgerline_deferral_kind = fields.Selection(
        [("expense", "Deferred Expense"), ("revenue", "Deferred Revenue")],
        compute="_compute_ledgerline_deferral_kind",
        help="Deferral kind derived from the account type.")

    @api.depends("account_id.internal_group")
    def _compute_ledgerline_deferral_kind(self):
        for line in self:
            group = line.account_id.internal_group
            line.ledgerline_deferral_kind = (
                "expense" if group == "expense" else "revenue" if group == "income" else False)

    @api.constrains("ledgerline_deferral_start_date", "ledgerline_deferral_end_date")
    def _check_ledgerline_deferral_dates(self):
        for line in self:
            start = line.ledgerline_deferral_start_date
            end = line.ledgerline_deferral_end_date
            if bool(start) != bool(end):
                raise UserError(self.env._(
                    "Set both the deferral start date and the deferral end date, or leave both empty."))
            if start and end < start:
                raise UserError(self.env._(
                    "The deferral end date must be on or after the start date."))

    def write(self, vals):
        if ({"ledgerline_deferral_start_date", "ledgerline_deferral_end_date"} & set(vals)
                and any(line.parent_state == "posted" for line in self)):
            raise UserError(self.env._(
                "Reset the document to draft to change its deferral dates."))
        return super().write(vals)

    # ------------------------------------------------------------------ #
    # Schedule
    # ------------------------------------------------------------------ #
    def _ledgerline_deferral_schedule(self, config=None):
        """Effective schedule of the line: ``[(entry_date, signed_amount), ...]``.

        Parts that end before the document date are merged into one catch-up
        part on the document date (§17.3, Q-DF-01). An empty list means the
        whole service period falls in the document's month: nothing to defer.
        """
        self.ensure_one()
        if not self.ledgerline_deferral_start_date or not self.ledgerline_deferral_end_date:
            return []
        move = self.move_id
        company = move.company_id
        kind = self.ledgerline_deferral_kind
        if not kind:
            return []
        config = config or company._ledgerline_deferral_get_config(kind)
        parts = compute_schedule(
            self.balance,
            self.ledgerline_deferral_start_date,
            self.ledgerline_deferral_end_date,
            method=config["method"],
            periodicity=config["periodicity"],
            fiscal_year_last=(int(company.fiscalyear_last_month), company.fiscalyear_last_day),  # (month, day)
            rounding=company.currency_id.round,
        )
        if not parts:
            return []
        document_date = move.date
        catch_up = 0.0
        future = []
        for date, amount in parts:
            if date < document_date:
                catch_up += amount
            else:
                future.append((date, amount))
        merged = {}
        for date, amount in future:
            merged[date] = merged.get(date, 0.0) + amount
        if catch_up:
            merged[document_date] = merged.get(document_date, 0.0) + catch_up
        if not merged:
            return []
        last_month_end = document_date.replace(day=calendar.monthrange(document_date.year, document_date.month)[1])
        if max(merged) <= last_month_end:
            return []
        return sorted(merged.items())
