# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Pre-lock checks of the Vietnam books (added to ``ledgerline.lock.date.wizard``).

Like the checks of ``ledgerline_closing`` they only *read* the ledger: what Community refuses is
still refused by ``_validate_locks``, and what is added here is a warning (R3 of the phase 3 plan).
"""
from odoo import fields, models
from odoo.fields import Domain
from odoo.tools.misc import format_date

from odoo.addons.ledgerline_closing.wizard.lock_date_wizard import LOCK_FIELD_ORDER

from ..closing import CLOSING_PREFIXES, RESULT_PREFIX, accounts_by_prefix, period_balances

B01 = "l10n_vn_tt99_statements.vn_report_b01"
SEVERITY_RANK = {"block": 0, "warn": 1, "ok": 2}
MAX_LISTED = 8


class LedgerlineLockCheck(models.TransientModel):
    _inherit = "ledgerline.lock.check"

    kind = fields.Selection(
        selection_add=[
            ("vn_closing", "Closing entries to 911"),
            ("vn_unbalanced", "Statement of financial position"),
            ("vn_unmapped", "Accounts outside the statement"),
            ("vn_retained", "Retained earnings 4212 / 4211"),
        ],
        ondelete={
            "vn_closing": "cascade", "vn_unbalanced": "cascade", "vn_unmapped": "cascade", "vn_retained": "cascade",
        },
    )


class LedgerlineLockDateWizard(models.TransientModel):
    _inherit = "ledgerline.lock.date.wizard"

    def _ledgerline_prepare_checks(self):
        checks = super()._ledgerline_prepare_checks()
        extra = self._vn_prepare_checks()
        if extra:
            checks += extra
            checks.sort(key=lambda c: (SEVERITY_RANK[c["severity"]], LOCK_FIELD_ORDER.index(c["lock_field"])))
            for sequence, check in enumerate(checks, start=1):
                check["sequence"] = sequence
        return checks

    def _vn_prepare_checks(self):
        """Checks of a Vietnamese company before the Global or Hard lock date moves forward."""
        self.ensure_one()
        report = self.env.ref(B01, raise_if_not_found=False)
        company = self.company_id
        if not report or not report._ledgerline_is_available(company):
            return []
        lines = {line.lock_field: line for line in self.line_ids}
        advancing = [lines[f] for f in ("fiscalyear_lock_date", "hard_lock_date")
                     if lines.get(f) and lines[f].is_advancing]
        if not advancing:
            return []
        line = max(advancing, key=lambda line: line.new_date)
        day = line.new_date
        year = company.compute_fiscalyear_dates(day)
        checks = []
        if day == year["date_to"]:
            checks.append(self._vn_check_closing(line.lock_field, company, year["date_from"], day))
        checks += self._vn_check_statement(line.lock_field, report, year["date_from"], day)
        return checks

    def _vn_check_closing(self, lock_field, company, date_from, date_to):
        """Income and expense accounts, and 911, must be at zero once the closing entries of the year are posted."""
        env = self.env
        _ = env._
        codes = self._vn_open_accounts(company, date_from, date_to)
        domain = Domain("id", "in", list(codes))
        if not codes:
            return self._ledgerline_check(
                lock_field, "vn_closing", "ok", 0,
                _("Income and expense accounts and 911 are closed on %(date)s", date=format_date(env, date_to)))
        shown = ", ".join(sorted(codes.values())[:MAX_LISTED]) + (" …" if len(codes) > MAX_LISTED else "")
        return self._ledgerline_check(
            lock_field, "vn_closing", "warn", len(codes),
            _("%(count)s income, expense or result accounts still have a balance from %(start)s to %(end)s "
              "(%(accounts)s): the closing entries to 911 and 4212 are missing — locking is allowed",
              count=len(codes), start=format_date(env, date_from), end=format_date(env, date_to), accounts=shown),
            model="account.account", domain=domain, name=_("Accounts to close"))

    def _vn_open_accounts(self, company, date_from, date_to):
        """``{account id: code}`` of the closing accounts (and 911) with a balance in the period, closing entries included."""
        accounts = accounts_by_prefix(self.env, company, (*CLOSING_PREFIXES, RESULT_PREFIX))
        return {account.id: account.code for account in period_balances(self.env, company, accounts, date_from, date_to)}

    def _vn_check_statement(self, lock_field, report, date_from, date_to):
        """What B01-DN itself warns about at the lock date: out of balance, accounts it does not read, 4212 left over."""
        _ = self.env._
        # refresh: a lock decision is never taken on a cached copy of the statement
        payload = report.ledgerline_get_report(
            {"period": {"preset": "custom", "date_from": fields.Date.to_string(date_from),
                        "date_to": fields.Date.to_string(date_to)}}, refresh=True)
        warnings = {w["type"]: w["message"] for w in payload["warnings"]}
        wanted = [
            ("unbalanced", "vn_unbalanced",
             _("Total assets and total resources agree on %(date)s", date=format_date(self.env, date_to))),
            ("unmapped_accounts", "vn_unmapped",
             _("Every account with a balance on %(date)s is read by the statement", date=format_date(self.env, date_to))),
            ("retained_not_transferred", "vn_retained", _("The profit of previous years is on 4211")),
        ]
        return [
            self._ledgerline_check(lock_field, kind, "warn", 1, warnings[warning] + " — " + _("locking is allowed"))
            if warning in warnings else self._ledgerline_check(lock_field, kind, "ok", 0, ok_message)
            for warning, kind, ok_message in wanted
        ]
