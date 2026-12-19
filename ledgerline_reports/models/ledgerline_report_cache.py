# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from ..engine import cache


class LedgerlineReportCache(models.Model):
    """Shared cache of computed report payloads (`05` §2.1, §3.1.8).

    Read and written by the engine with SQL (independent cursor for writes);
    the ORM model only defines the table, access rights and the cleanup cron.
    """

    _name = "ledgerline.report.cache"
    _description = "Report Result Cache"
    _log_access = False
    _order = "last_hit_at desc"

    key = fields.Char(size=64, required=True, index=True)
    report_id = fields.Many2one("account.report", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="cascade")
    company_ids_key = fields.Char(required=True)
    snapshot = fields.Char(required=True)
    own_txid = fields.Char(help="Transaction id of the computation, when it had one (same-transaction changes).")
    computed_at = fields.Datetime(required=True)
    last_hit_at = fields.Datetime(index=True)
    hit_count = fields.Integer()
    payload = fields.Binary(attachment=False)
    payload_size = fields.Integer()
    definition_version = fields.Char()

    _key_unique = models.Constraint("UNIQUE(key)", "A cache key is unique.")
    _company_hit_idx = models.Index("(company_id, last_hit_at)")

    @api.model
    def _ledgerline_cron_cleanup(self):
        cache.cleanup(self.env.cr)
