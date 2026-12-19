# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import json
import re

from odoo import models

from ..services.write_off import parse_label_amount


class AccountReconcileModel(models.Model):
    _inherit = "account.reconcile.model"

    def _ledgerline_match_text(self, st_line):
        """Label + transaction details + notes, searched by the "Label" condition."""
        parts = [st_line.payment_ref or ""]
        if st_line.transaction_details:
            details = st_line.transaction_details
            parts.append(details if isinstance(details, str) else json.dumps(details, ensure_ascii=False))
        if st_line.narration:
            parts.append(str(st_line.narration))
        return "\n".join(parts)

    def _ledgerline_is_applicable(self, st_line):
        """Conditions of the Community model fields (journals, amount, label, partners)."""
        self.ensure_one()
        if self.match_journal_ids and st_line.journal_id not in self.match_journal_ids:
            return False
        amount = abs(st_line.amount)
        if self.match_amount == "lower" and amount > self.match_amount_max:
            return False
        if self.match_amount == "greater" and amount < self.match_amount_min:
            return False
        if self.match_amount == "between" and not (self.match_amount_min <= amount <= self.match_amount_max):
            return False
        if self.match_label and self.match_label_param:
            text = self._ledgerline_match_text(st_line)
            if self.match_label == "contains" and self.match_label_param.lower() not in text.lower():
                return False
            if self.match_label == "not_contains" and self.match_label_param.lower() in text.lower():
                return False
            if self.match_label == "match_regex":
                try:
                    if not re.search(self.match_label_param, text, re.IGNORECASE):
                        return False
                except re.error:
                    return False
        return not (self.match_partner_ids and st_line.partner_id.commercial_partner_id not in self.match_partner_ids)

    def _ledgerline_get_write_off_specs(self, st_line, residual, amount_override=None):
        """Lines of the model applied on ``residual`` (transaction currency, counterpart sign:
        debit > 0), following the Community ``amount_type`` (BR-BK-10).

        :return: (specs, regex_failed) — each spec: account, label, taxes, analytic_distribution,
            partner, amount_currency (counterpart sign).
        """
        self.ensure_one()
        currency = st_line.foreign_currency_id or st_line.journal_id.currency_id or st_line.company_id.currency_id
        transaction_total = -(st_line.amount_currency if st_line.foreign_currency_id else st_line.amount)
        specs = []
        regex_failed = False
        remaining = residual
        for line in self.line_ids:
            if currency.is_zero(remaining):
                break
            if line.amount_type == "fixed":
                amount = currency.round(-line.amount)
            elif line.amount_type == "percentage":
                amount = currency.round(remaining * line.amount / 100.0)
            elif line.amount_type == "percentage_st_line":
                amount = currency.round(transaction_total * line.amount / 100.0)
            else:  # regex
                value = None
                if amount_override not in (None, False, ""):
                    value = abs(float(amount_override))
                else:
                    value = parse_label_amount(line.amount_string, self._ledgerline_match_text(st_line))
                if value is None:
                    regex_failed = True
                    continue
                amount = currency.round(value if remaining > 0 else -value)
            if not line.account_id:
                continue
            specs.append({
                "account": line.account_id,
                "label": line.label,
                "taxes": line.tax_ids,
                "analytic_distribution": line.analytic_distribution,
                "partner": line.partner_id,
                "amount_currency": amount,
            })
            remaining = currency.round(remaining - amount)
        return specs, regex_failed
