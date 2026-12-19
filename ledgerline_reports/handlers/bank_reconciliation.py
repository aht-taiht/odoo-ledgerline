# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Bank Reconciliation Report (BR-BRR-01..02) for one bank journal at date D.

(a) balance of the bank account per GL; (b) ending balance of the last
statement <= D; (c) transactions not in a statement; (d) unreconciled
transactions (information); (e) outstanding receipts / payments on the
journal's payment method accounts; (f) other entries on the bank account not
created from transactions. Difference = (a) - [(b) + (c) + (f)].
"""
from odoo import models
from odoo.fields import Domain
from odoo.tools import SQL, format_amount

PREFIX = "H:brr/"


class LedgerlineHandlerBankReconciliation(models.AbstractModel):
    _name = "ledgerline.handler.bank.reconciliation"
    _inherit = "ledgerline.report.handler"
    _description = "Bank Reconciliation Report Handler"

    def _ledgerline_ignores_comparison(self):
        return True

    def _brr_journals(self):
        return self.env["account.journal"].search(
            [("type", "in", ("bank", "cash", "credit")), ("company_id", "in", self.env.companies.ids)])

    def _ledgerline_option_specs(self, report):
        journals = self._brr_journals()
        return {"bank_journal_id": journals[:1].id or False}

    def _ledgerline_option_choices(self, report):
        return {"bank_journal_id": [(j.id, j.display_name) for j in self._brr_journals()]}

    def _ledgerline_clean_extra(self, report, extra):
        journals = self._brr_journals()
        try:
            journal_id = int(extra.get("bank_journal_id") or 0)
        except (TypeError, ValueError):
            journal_id = 0
        return {"bank_journal_id": journal_id if journal_id in journals.ids else (journals[:1].id or False)}

    def _brr_journal(self, comp):
        return self.env["account.journal"].browse(comp.options.extra_dict().get("bank_journal_id") or [])

    def _brr_outstanding_accounts(self, journal):
        lines = journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids
        return lines.payment_account_id - journal.default_account_id

    def _ledgerline_compute(self, report, comp):
        _ = self.env._
        group = comp.column_groups[0]
        journal = self._brr_journal(comp)
        columns = [
            {"key": f"{group['key']}:count", "label": _("Lines"), "group_key": group["key"], "group_label": group["label"],
             "expression_label": "count", "figure_type": "integer", "blank_if_zero": True, "sortable": False},
            {"key": f"{group['key']}:amount", "label": _("Amount"), "group_key": group["key"], "group_label": group["label"],
             "expression_label": "amount", "figure_type": "monetary", "blank_if_zero": False, "sortable": False},
        ]
        if not journal:
            return {"columns": columns, "lines": [], "warnings": [{"type": "no_journal", "level": "warning",
                    "message": _("Create a bank journal to use this report.")}]}
        values = self._brr_values(comp, journal)
        labels = {
            "gl": _("Balance of %(account)s per the general ledger", account=journal.default_account_id.display_name),
            "statement": _("Last statement ending balance"),
            "no_statement": _("Transactions not in a statement"),
            "unreconciled": _("Unreconciled transactions (information)"),
            "outstanding_in": _("Outstanding receipts"),
            "outstanding_out": _("Outstanding payments"),
            "other": _("Other entries on the bank account, not from transactions"),
            "difference": _("Difference"),
        }
        audit_keys = {"gl", "outstanding_in", "outstanding_out", "other"}
        lines = []
        for key in ("gl", "statement", "no_statement", "other", "unreconciled", "outstanding_in", "outstanding_out",
                    "difference"):
            count, amount = values[key]
            lines.append({"id": f"{PREFIX}{key}", "parent": None, "name": labels[key], "depth": 1,
                          "hl": 0 if key in ("gl", "difference") else 1,
                          "kind": "total" if key == "difference" else "group", "v": [count, amount], "fl": {},
                          "audit": [False, key in audit_keys], "foldable": False})
        warnings = []
        if not comp.is_zero(values["difference"][1]):
            warnings.append({"type": "difference", "level": "danger", "message": _(
                "The bank account balance differs from the statements by %(amount)s. Check the lines above "
                "(transactions not in a statement, other entries).",
                amount=format_amount(self.env, values["difference"][1], journal.currency_id or comp.currency))})
        return {"columns": columns, "lines": lines, "warnings": warnings}

    @staticmethod
    def _brr_foreign(comp, journal):
        """Statements and transactions are in the currency of the journal: when it is not the company currency,
        the book side must be read in that currency too, or the difference is off by the exchange rate (F-17)."""
        return bool(journal.currency_id) and journal.currency_id != comp.currency

    def _brr_domains(self, comp, journal):
        date_to = comp.options.date_to
        base = comp.base_domain(None, date_to)
        if self._brr_foreign(comp, journal):
            base &= Domain("currency_id", "=", journal.currency_id.id)  # other currencies cannot be added up
        bank_account = journal.default_account_id
        return {
            "gl": base & Domain("account_id", "=", bank_account.id),
            "other": base & Domain("account_id", "=", bank_account.id) & Domain("move_id.statement_line_id", "=", False),
            "outstanding_in": base & Domain("account_id", "in", self._brr_outstanding_accounts(journal).ids)
            & Domain("reconciled", "=", False) & Domain("balance", ">", 0) & Domain("journal_id", "=", journal.id),
            "outstanding_out": base & Domain("account_id", "in", self._brr_outstanding_accounts(journal).ids)
            & Domain("reconciled", "=", False) & Domain("balance", "<", 0) & Domain("journal_id", "=", journal.id),
        }

    def _brr_values(self, comp, journal):
        date_to = comp.options.date_to
        values = {}
        column = "amount_currency" if self._brr_foreign(comp, journal) else "balance"
        for key, domain in self._brr_domains(comp, journal).items():
            query = comp.aml_query(domain)
            [(count, amount)] = self.env.execute_query(query.select(
                SQL("COUNT(*)"), SQL("COALESCE(SUM(%s), 0)", SQL.identifier(query.table._alias, column))))
            values[key] = (count, amount)
        StLine = self.env["account.bank.statement.line"]
        statement = self.env["account.bank.statement"].search(
            [("journal_id", "=", journal.id), ("date", "<=", date_to)], order="date desc, id desc", limit=1)
        values["statement"] = (len(statement), statement.balance_end_real if statement else 0.0)
        base_lines = [("journal_id", "=", journal.id), ("date", "<=", date_to), ("state", "=", "posted")]
        no_statement = StLine._read_group(base_lines + [("statement_id", "=", False)], [], ["__count", "amount:sum"])
        unreconciled = StLine._read_group(base_lines + [("is_reconciled", "=", False)], [], ["__count", "amount:sum"])
        values["no_statement"] = (no_statement[0][0], no_statement[0][1] or 0.0)
        values["unreconciled"] = (unreconciled[0][0], unreconciled[0][1] or 0.0)
        difference = values["gl"][1] - (values["statement"][1] + values["no_statement"][1] + values["other"][1])
        values["difference"] = (None, difference)
        return values

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        journal = self._brr_journal(comp)
        key = (line_id or "").removeprefix(PREFIX)
        return self._brr_domains(comp, journal).get(key) if journal else None
