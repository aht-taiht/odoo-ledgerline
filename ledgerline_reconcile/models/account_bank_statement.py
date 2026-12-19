# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class AccountBankStatement(models.Model):
    _inherit = "account.bank.statement"

    ledgerline_line_count = fields.Integer(string="Number of transactions", compute="_compute_ledgerline_counts")
    ledgerline_to_reconcile_count = fields.Integer(string="To reconcile", compute="_compute_ledgerline_counts")
    ledgerline_status = fields.Selection(
        [("valid", "Valid"), ("incomplete", "Incomplete"), ("invalid", "Invalid")],
        string="Status", compute="_compute_ledgerline_counts",
    )

    def _compute_ledgerline_counts(self):
        totals = {}
        for statement, reconciled, count in self.env["account.bank.statement.line"]._read_group(
            [("statement_id", "in", self.ids)], ["statement_id", "is_reconciled"], ["__count"],
        ):
            entry = totals.setdefault(statement.id, [0, 0])
            entry[0] += count
            if not reconciled:
                entry[1] += count
        for statement in self:
            total, open_count = totals.get(statement.id, (0, 0))
            statement.ledgerline_line_count = total
            statement.ledgerline_to_reconcile_count = open_count
            statement.ledgerline_status = (
                "invalid" if not statement.is_valid else "incomplete" if not statement.is_complete else "valid"
            )

    def action_ledgerline_reconcile(self):
        """S-05 "Reconcile": the workspace filtered on this statement."""
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id("ledgerline_reconcile.ledgerline_bank_reconcile_action")
        action["context"] = {"ledgerline_journal_id": self.journal_id.id, "ledgerline_statement_id": self.id}
        return action

    def action_ledgerline_open_lines(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id("ledgerline_reconcile.ledgerline_bank_statement_line_action")
        action["domain"] = [("statement_id", "=", self.id)]
        action["context"] = {"search_default_statement_id": self.id, "default_statement_id": self.id,
                             "default_journal_id": self.journal_id.id}
        return action

    def action_ledgerline_open_to_reconcile(self):
        action = self.action_ledgerline_open_lines()
        action["context"]["search_default_to_reconcile"] = 1
        return action
