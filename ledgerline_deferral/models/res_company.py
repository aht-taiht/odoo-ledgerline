# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_date

KINDS = ("expense", "revenue")


class ResCompany(models.Model):
    _inherit = "res.company"

    ledgerline_deferral_expense_journal_id = fields.Many2one(
        "account.journal", string="Deferred expense journal", check_company=True,
        domain="[('type', '=', 'general')]", ondelete="set null",
        help="Journal of the entries that move bill lines to the deferred expense account.")
    ledgerline_deferral_expense_account_id = fields.Many2one(
        "account.account", string="Deferred expense account", check_company=True,
        domain="[('account_type', 'in', ('asset_prepayments', 'asset_current', 'asset_non_current'))]",
        ondelete="set null")
    ledgerline_deferral_expense_mode = fields.Selection(
        [("on_validation", "On bill validation"), ("manual", "Manually, from the report")],
        string="Generate deferred expenses", default="on_validation", required=True)
    ledgerline_deferral_expense_method = fields.Selection(
        [("day", "Days"), ("month", "Months"), ("full_months", "Full months")],
        string="Expense computation", default="month", required=True)
    ledgerline_deferral_expense_periodicity = fields.Selection(
        [("month", "Monthly"), ("quarter", "Quarterly"), ("year", "Yearly")],
        string="Expense period", default="month", required=True)

    ledgerline_deferral_revenue_journal_id = fields.Many2one(
        "account.journal", string="Deferred revenue journal", check_company=True,
        domain="[('type', '=', 'general')]", ondelete="set null",
        help="Journal of the entries that move invoice lines to the deferred revenue account.")
    ledgerline_deferral_revenue_account_id = fields.Many2one(
        "account.account", string="Deferred revenue account", check_company=True,
        domain="[('account_type', 'in', ('liability_current', 'liability_non_current'))]",
        ondelete="set null")
    ledgerline_deferral_revenue_mode = fields.Selection(
        [("on_validation", "On invoice validation"), ("manual", "Manually, from the report")],
        string="Generate deferred revenue", default="on_validation", required=True)
    ledgerline_deferral_revenue_method = fields.Selection(
        [("day", "Days"), ("month", "Months"), ("full_months", "Full months")],
        string="Revenue computation", default="month", required=True)
    ledgerline_deferral_revenue_periodicity = fields.Selection(
        [("month", "Monthly"), ("quarter", "Quarterly"), ("year", "Yearly")],
        string="Revenue period", default="month", required=True)

    ledgerline_deferral_future_posting = fields.Selection(
        [("at_date", "Post automatically on their date"), ("now", "Post immediately")],
        string="Future deferral entries", default="at_date", required=True)

    # ------------------------------------------------------------------ #
    # Configuration used by the generation and by the report
    # ------------------------------------------------------------------ #
    def _ledgerline_deferral_field(self, kind, name):
        return f"ledgerline_deferral_{kind}_{name}"

    def _ledgerline_deferral_get_config(self, kind):
        """Effective configuration of ``kind`` for this company.

        A branch without its own journal/account uses the root company's values
        (the chart of accounts is shared, as Community does for accounting data).
        """
        self.ensure_one()
        root = self.root_id or self
        values = {}
        for name in ("journal_id", "account_id"):
            field = self._ledgerline_deferral_field(kind, name)
            values[name] = self[field] or root[field]
        for name in ("mode", "method", "periodicity"):
            values[name] = self[self._ledgerline_deferral_field(kind, name)]
        values["future_posting"] = self.ledgerline_deferral_future_posting
        values["company"] = self
        return values

    def _ledgerline_deferral_set_defaults(self, template_code=False):
        """Fill empty journal/account settings from the chart template (§17.13)."""
        for company in self:
            code = template_code or company.chart_template
            journal = company.ledgerline_deferral_expense_journal_id
            if not journal:
                journal = (company.automatic_entry_default_journal_id
                           or self.env["account.journal"].search([
                               ("type", "=", "general"), ("company_id", "=", company.id)], limit=1))
                company.ledgerline_deferral_expense_journal_id = journal
                company.ledgerline_deferral_revenue_journal_id = journal
            if not code:
                continue
            chart = self.env["account.chart.template"].with_company(company)
            data = chart._get_chart_template_model_data(code, "res.company")
            values = data.get(company.id) or next(iter(data.values()), {})
            if not company.ledgerline_deferral_expense_account_id:
                accounts = self.env["account.account"].with_company(company)
                company.ledgerline_deferral_expense_account_id = (
                    company._ledgerline_deferral_template_account(chart, values, "deferred_expense_account_id")
                    or accounts.search(
                        accounts._check_company_domain(company) + [("account_type", "=", "asset_prepayments")],
                        limit=1)
                )
            if not company.ledgerline_deferral_revenue_account_id:
                company.ledgerline_deferral_revenue_account_id = (
                    company._ledgerline_deferral_template_account(chart, values, "deferred_revenue_account_id"))

    def _ledgerline_deferral_template_account(self, chart, values, key):
        xmlid = values.get(key)
        if not xmlid:
            return self.env["account.account"]
        record = chart.ref(xmlid, raise_if_not_found=False)
        if record and record._name == "account.account" and (self | self.root_id) & record.company_ids:
            return record
        return self.env["account.account"]

    # ------------------------------------------------------------------ #
    # Validation and helpers
    # ------------------------------------------------------------------ #
    @api.constrains("ledgerline_deferral_expense_journal_id", "ledgerline_deferral_revenue_journal_id",
                    "ledgerline_deferral_expense_account_id", "ledgerline_deferral_revenue_account_id")
    def _check_ledgerline_deferral_settings(self):
        forbidden = {"income", "expense", "asset_receivable", "liability_payable"}
        for company in self:
            for kind in KINDS:
                config = company._ledgerline_deferral_get_config(kind)
                if config["journal_id"] and config["journal_id"].type != "general":
                    raise ValidationError(self.env._(
                        "The deferral journal must be a Miscellaneous Operations journal."))
                account = config["account_id"]
                if account and account.account_type in forbidden:
                    raise ValidationError(self.env._(
                        "The deferred %(kind)s account cannot be an income, expense, receivable or payable account.",
                        kind=kind))

    def _ledgerline_deferral_check_lock(self, journal, dates):
        """Human readable lock-date message for the given entry dates (§17.4.7)."""
        self.ensure_one()
        messages = []
        for day in sorted({day for day in dates if day}):
            locks = self._get_violated_lock_dates(day, False, journal)
            if locks:
                messages.append(self.env._(
                    "Entries cannot be dated on %(date)s: %(locks)s.",
                    date=format_date(self.env, day),
                    locks=self._format_lock_dates(locks),
                ))
        return "\n".join(messages)
