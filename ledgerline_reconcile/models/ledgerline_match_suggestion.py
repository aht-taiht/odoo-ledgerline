# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LedgerlineMatchSuggestion(models.Model):
    """Match proposal computed in advance by auto-match (BR-AM-07, ADR-T11). Technical cache:
    dropped when the transaction or the proposed items change (fingerprints)."""

    _name = "ledgerline.match.suggestion"
    _description = "Bank Match Suggestion"
    _check_company_auto = True

    st_line_id = fields.Many2one(
        "account.bank.statement.line", string="Transaction", required=True, index=True, ondelete="cascade",
    )
    company_id = fields.Many2one(related="st_line_id.company_id", store=True, index=True)
    journal_id = fields.Many2one(related="st_line_id.journal_id", store=True, index=True)
    kind = fields.Selection([("items", "Open items"), ("model", "Reconciliation model")], required=True)
    move_line_ids = fields.Many2many(
        "account.move.line", relation="ledgerline_match_suggestion_aml_rel",
        column1="suggestion_id", column2="move_line_id", string="Proposed items",
    )
    reco_model_id = fields.Many2one("account.reconcile.model", string="Reconciliation model", ondelete="cascade")
    partner_id = fields.Many2one("res.partner", string="Proposed partner", ondelete="set null")
    confidence = fields.Selection(
        [("high", "High"), ("medium", "Medium"), ("none", "No suggestion")], required=True,
        help="No suggestion: nothing found, kept so that opening the transaction needs no search.")
    reason_codes = fields.Json()
    instructions = fields.Json(help="Reconciliation instructions pre-selected in the workspace.")
    amount_difference = fields.Float(help="Transaction amount minus the proposed items, in transaction currency.")
    st_line_fingerprint = fields.Char(required=True)
    candidates_fingerprint = fields.Char(required=True)
    run_id = fields.Many2one("ledgerline.automatch.run", string="Auto-match run", ondelete="set null", index=True)
    computed_at = fields.Datetime(required=True)

    _st_line_unique = models.Constraint("UNIQUE(st_line_id)", "A transaction has at most one suggestion.")
