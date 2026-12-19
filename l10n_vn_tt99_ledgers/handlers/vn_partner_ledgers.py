# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Books of one partner at a time: the S31-DN detailed ledgers of payments with customers and with suppliers.

On screen the balance is debit minus credit in both books (a payable shows as a negative figure): the engine keeps the
opening balance, the running balance and the exports on one convention. The statutory print follows the form of
Appendix III of TT99, a debit and a credit balance column, unless the company keeps one signed column.
(The technical names s10 / s21 are those of the first release.)
"""
from odoo import models

from . import vn_lines

BASES = ["ledgerline.handler.vn.pairs", "ledgerline.handler.partner.ledger", "ledgerline.handler.vn.base"]


class LedgerlineHandlerVnPartnerBook(models.AbstractModel):
    _name = "ledgerline.handler.vn.partner.book"
    _inherit = BASES
    _description = "Vietnam Partner Ledger (S31-DN) Base Handler"

    def _vn_statutory_table(self, source, form):
        index = next((i for i, c in enumerate(source.columns) if c["expression_label"] == "balance"), None)
        if index is None or not source.comp.company.ledgerline_vn_partner_balance_split:
            return super()._vn_statutory_table(source, form)
        _ = self.env._
        balance_column = source.columns[index]
        columns = []
        for i, column in enumerate(source.columns):
            if i == index:
                columns += [{"label": _("Debit"), "group": _("Balance"), "numeric": True},
                            {"label": _("Credit"), "group": _("Balance"), "numeric": True}]
            elif column["expression_label"] in ("debit", "credit"):
                columns.append({"label": column["label"], "group": _("Transactions"), "numeric": True})
            else:
                columns.append({"label": column["label"], "group": "", "numeric": False})
        rows = []
        for row in source.iter_rows():
            cells = []
            for i, (value, column) in enumerate(zip(row["values"], source.columns, strict=False)):
                if i != index:
                    cells.append(self._vn_cell(source, value, column))
                    continue
                amount = value if isinstance(value, (int, float)) else 0.0
                cells += [self._vn_cell(source, amount, balance_column) if amount > 0 else "",
                          self._vn_cell(source, -amount, balance_column) if amount < 0 else ""]
            rows.append({"name": row["name"], "depth": row["depth"], "bold": self._vn_row_bold(row), "cells": cells})
        return columns, rows, [str(i + 1) for i in range(len(columns))]


class LedgerlineHandlerVnS10(models.AbstractModel):
    _name = "ledgerline.handler.vn.s10"
    _inherit = "ledgerline.handler.vn.partner.book"
    _description = "Vietnam S31 Receivable Ledger Handler"
    _ll_prefix = "H:vn_s10/partner_id:"
    _ll_total_id = "H:vn_s10/total"
    _vn_prefixes = ("131",)
    _vn_labels = {"balance": "Receivable balance"}

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("DETAILED LEDGER OF PAYMENTS WITH CUSTOMERS"), "S31-DN")


class LedgerlineHandlerVnS21(models.AbstractModel):
    _name = "ledgerline.handler.vn.s21"
    _inherit = "ledgerline.handler.vn.partner.book"
    _description = "Vietnam S31 Payable Ledger Handler"
    _ll_prefix = "H:vn_s21/partner_id:"
    _ll_total_id = "H:vn_s21/total"
    _vn_prefixes = ("331",)
    _vn_labels = {"balance": "Payable balance"}

    def _vn_statutory_form(self, source):
        return vn_lines.book_form(self.env, self.env._("DETAILED LEDGER OF PAYMENTS WITH SUPPLIERS"), "S31-DN")
