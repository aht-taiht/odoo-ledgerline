# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from ..parsers import file_kind

BANK_TYPES = ("bank", "cash", "credit")


class AccountJournal(models.Model):
    _inherit = "account.journal"

    ledgerline_automatch = fields.Boolean(
        string="Auto-match", default=True,
        help="Transactions of this journal are matched automatically every night and after each import.",
    )
    ledgerline_import_mapping_id = fields.Many2one(
        "ledgerline.import.mapping", string="Import mapping", ondelete="set null", check_company=True,
    )
    ledgerline_automatch_error_count = fields.Integer(compute="_compute_ledgerline_automatch_error_count")

    def _compute_ledgerline_automatch_error_count(self):
        counts = {
            journal.id: count
            for journal, count in self.env["ledgerline.automatch.error"]._read_group(
                [("journal_id", "in", self.ids), ("st_line_id.is_reconciled", "=", False)],
                ["journal_id"], ["__count"],
            )
        }
        for journal in self:
            journal.ledgerline_automatch_error_count = counts.get(journal.id, 0)

    def _get_bank_statements_available_sources(self):
        return [*super()._get_bank_statements_available_sources(),
                ("ledgerline_file_import", self.env._("File Import (CSV/XLSX)"))]

    # ------------------------------------------------------------------
    # Dashboard (S-17)
    # ------------------------------------------------------------------
    def _fill_bank_cash_dashboard_data(self, dashboard_data):
        super()._fill_bank_cash_dashboard_data(dashboard_data)
        bank_journals = self.filtered(lambda j: j.type in BANK_TYPES)
        if not bank_journals:
            return
        # One grouped query for every card (no N+1).
        errors = {
            journal.id: count
            for journal, count in self.env["ledgerline.automatch.error"].sudo()._read_group(  # sudo: counters only
                [("journal_id", "in", bank_journals.ids), ("st_line_id.is_reconciled", "=", False),
                 ("company_id", "in", self.env.companies.ids)],
                ["journal_id"], ["__count"],
            )
        }
        for journal in bank_journals:
            dashboard_data[journal.id]["ledgerline_automatch_errors"] = errors.get(journal.id, 0)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_ledgerline_open_reconcile(self):
        """Dashboard "Reconcile (n)": the workspace on this journal."""
        action = self.env["ir.actions.actions"]._for_xml_id("ledgerline_reconcile.ledgerline_bank_reconcile_action")
        action["context"] = {"ledgerline_journal_id": self[:1].id}
        return action

    def action_ledgerline_import_statement(self):
        """Dashboard / workspace "Import": upload dialog with this journal."""
        action = self.env["ir.actions.actions"]._for_xml_id("ledgerline_reconcile.ledgerline_statement_import_action")
        action["context"] = {"default_journal_id": self[:1].id, "dialog_size": "medium"}
        return action

    def action_ledgerline_open_automatch_errors(self):
        action = self.env["ir.actions.actions"]._for_xml_id("ledgerline_reconcile.ledgerline_automatch_error_action")
        action["domain"] = [("journal_id", "=", self[:1].id), ("st_line_id.is_reconciled", "=", False)]
        return action

    # ------------------------------------------------------------------
    # Files dropped on a bank card go to the statement import (S-17)
    # ------------------------------------------------------------------
    def create_document_from_attachment(self, attachment_ids):
        journal = self or self.browse(self.env.context.get("default_journal_id"))
        attachments = self.env["ir.attachment"].browse(attachment_ids)
        if len(journal) == 1 and journal.type in BANK_TYPES and len(attachments) == 1:
            raw = bytes(attachments.raw or b"")
            kind = file_kind(raw[:8], attachments.name)
            if kind in ("csv", "xlsx") and attachments.name.lower().endswith((".csv", ".txt", ".xlsx", ".xlsm")):
                wizard = self.env["ledgerline.statement.import"].create({
                    "journal_id": journal.id, "file_data": attachments.raw, "file_name": attachments.name,
                })
                attachments.unlink()
                return wizard.action_upload()
        return super().create_document_from_attachment(attachment_ids)

    @api.model
    def _ledgerline_bank_journals_summary(self):
        """Journals for the workspace switcher: id, name, number to reconcile (one query)."""
        journals = self.search([
            *self._check_company_domain(self.env.companies), ("type", "in", BANK_TYPES),
        ])
        counts = {
            journal.id: count
            for journal, count in self.env["account.bank.statement.line"]._read_group(
                [("journal_id", "in", journals.ids), ("is_reconciled", "=", False), ("state", "=", "posted"),
                 ("move_id.review_state", "not in", ("todo", "anomaly"))],
                ["journal_id"], ["__count"],
            )
        }
        return [{"id": j.id, "name": j.display_name, "to_reconcile": counts.get(j.id, 0),
                 "currency_id": (j.currency_id or j.company_id.currency_id).id} for j in journals]
