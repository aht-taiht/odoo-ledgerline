# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.tools import SQL

PRECOMMIT_KEY = "ledgerline.changed_companies"


class LedgerlineLedgerChange(models.Model):
    """One row per company and per database transaction that changed the ledger.

    Written in a precommit hook (same transaction as the change, so it becomes
    visible exactly when the change does). Read by the cache validity check
    with ``pg_visible_in_snapshot`` (`05` §3.1.8).
    """

    _name = "ledgerline.ledger.change"
    _description = "Ledger Change Log"
    _log_access = False
    _order = "changed_at desc, id desc"

    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="cascade")
    txid = fields.Char(required=True)
    changed_at = fields.Datetime(required=True)

    _company_txid_unique = models.Constraint(
        "UNIQUE(company_id, txid)",
        "A transaction is logged once per company.",
    )
    _company_changed_idx = models.Index("(company_id, changed_at)")

    @api.model
    def ledgerline_mark_ledger_changed(self, company_ids):
        """Public hook: mark the ledger of ``company_ids`` as changed in the current
        transaction. Modules writing journal items with raw SQL should call it so
        that cached report figures are recomputed."""
        company_ids = {cid for cid in (company_ids or []) if cid}
        if not company_ids:
            return
        cr = self.env.cr
        pending = cr.precommit.data.setdefault(PRECOMMIT_KEY, set())
        if not pending:
            cr.precommit.add(self._ledgerline_flush_changes)
        pending.update(company_ids)

    def _ledgerline_flush_changes(self):
        cr = self.env.cr
        company_ids = cr.precommit.data.pop(PRECOMMIT_KEY, set())
        if not company_ids:
            return
        cr.execute(SQL(
            """INSERT INTO ledgerline_ledger_change (company_id, txid, changed_at)
               SELECT company_id, pg_current_xact_id()::text, clock_timestamp() AT TIME ZONE 'UTC'
                 FROM unnest(%s::int[]) AS company_id
               ON CONFLICT (company_id, txid) DO UPDATE SET changed_at = EXCLUDED.changed_at""",
            sorted(company_ids),
        ))
