# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Personal income tax withheld, from the ledger (account 3335): opening, withheld, paid, closing.

The declaration by employee needs payroll; without it the books still say what was withheld and paid.
"""
from odoo import models


class LedgerlineHandlerVnPit(models.AbstractModel):
    _name = "ledgerline.handler.vn.pit"
    _inherit = "ledgerline.handler.vn.base"
    _description = "Vietnam Personal Income Tax Handler"

    def _vn_statutory_form(self, source):
        _ = self.env._
        return {
            "title": _("PERSONAL INCOME TAX WITHHELD"),
            "number": "",
            "legal": _("(Issued under Circular No. 99/2025/TT-BTC dated 27/10/2025 of the Ministry of Finance)"),
            "short_name": "PIT-DN",
            "period": "range",
        }
