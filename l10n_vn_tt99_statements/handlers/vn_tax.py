# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""VAT return 01/GTGT of ``l10n_vn``: Ledgerline generic tax handler + statutory print layout (F-VN-06)."""
from odoo import models


class LedgerlineHandlerVnTax(models.AbstractModel):
    _name = "ledgerline.handler.vn.tax"
    _inherit = ["ledgerline.handler.generic.tax", "ledgerline.handler.vn.base"]
    _description = "Vietnam VAT Return Handler"

    def _vn_statutory_form(self, source):
        _ = self.env._
        return {
            "title": _("VALUE ADDED TAX RETURN"),
            "subtitle": _("(Deduction method)"),
            "number": _("Form No. 01/GTGT"),
            "legal": "",
            "short_name": "01/GTGT",
            "period": "range",
        }

    def _vn_statutory_table(self, source, form):
        columns = [{"label": c["label"], "group": "", "numeric": c["figure_type"] in ("monetary", "integer", "float")}
                   for c in source.columns]
        return columns, self._vn_table_rows(source), [str(i + 1) for i in range(len(columns))]
