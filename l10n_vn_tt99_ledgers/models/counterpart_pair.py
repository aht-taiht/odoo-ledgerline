# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import models


class CounterpartPair(models.Model):
    _inherit = "l10n_vn_tt99.counterpart.pair"

    # The books join the pairs on their debit or credit journal item, once per page: without these two indexes each page
    # reads the whole table. (To be moved to the fields of l10n_vn_tt99_counterpart with their next release.)
    _debit_line_idx = models.Index("(debit_line_id)")
    _credit_line_idx = models.Index("(credit_line_id)")
