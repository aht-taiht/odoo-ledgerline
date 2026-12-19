# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Books of one account at a time: S03b general ledger, S38 account detail, S07a cash book, S08 bank book.

The technical names (s02c, s31) are those of the first release; the form numbers are those of Appendix III of TT99.
"""
from odoo import models

from . import vn_lines

BASES = ["ledgerline.handler.vn.pairs", "ledgerline.handler.general.ledger", "ledgerline.handler.vn.base"]


class LedgerlineHandlerVnS03b(models.AbstractModel):
    _name = "ledgerline.handler.vn.s03b"
    _inherit = BASES
    _description = "Vietnam S03b General Ledger Handler"
    _ll_prefix = "H:vn_s03b/account_id:"
    _ll_total_id = "H:vn_s03b/total"

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("GENERAL LEDGER"), "S03b-DN")


class LedgerlineHandlerVnS38(models.AbstractModel):
    _name = "ledgerline.handler.vn.s38"
    _inherit = BASES
    _description = "Vietnam S38 Account Detail Handler"
    _ll_prefix = "H:vn_s38/account_id:"
    _ll_total_id = "H:vn_s38/total"
    _vn_keys = ("date", "voucher", "label", "partner", "counterpart", "debit", "credit", "balance")

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("ACCOUNT DETAIL LEDGER"), "S38-DN", landscape=True)


class LedgerlineHandlerVnS02c(models.AbstractModel):
    _name = "ledgerline.handler.vn.s02c"
    _inherit = BASES
    _description = "Vietnam S07a Cash Book Handler"
    _ll_prefix = "H:vn_s02c/account_id:"
    _ll_total_id = "H:vn_s02c/total"
    _vn_prefixes = ("111",)
    _vn_labels = {"debit": "Receipts", "credit": "Payments", "balance": "Cash in hand"}

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("DETAILED CASH BOOK"), "S07a-DN")


class LedgerlineHandlerVnS31(models.AbstractModel):
    _name = "ledgerline.handler.vn.s31"
    _inherit = BASES
    _description = "Vietnam S08 Bank Book Handler"
    _ll_prefix = "H:vn_s31/account_id:"
    _ll_total_id = "H:vn_s31/total"
    _vn_prefixes = ("112",)
    _vn_labels = {"debit": "Deposited", "credit": "Withdrawn", "balance": "Balance in bank"}


    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("DEMAND DEPOSIT BOOK"), "S08-DN")
