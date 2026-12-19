# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Balance Sheet: definition-based, plus the control line Assets = Liabilities +
Equity shown as a banner when broken (BR-BS-04)."""
from odoo import models
from odoo.tools import format_amount


class LedgerlineHandlerBalanceSheet(models.AbstractModel):
    _name = "ledgerline.handler.balance.sheet"
    _inherit = "ledgerline.report.handler"
    _description = "Balance Sheet Handler"

    def _ledgerline_control_checks(self, report, comp, lines):
        by_code = {line.get("code"): line for line in lines if line.get("code")}
        assets, resources = by_code.get("TA"), by_code.get("LE")
        if not assets or not resources:
            return []
        warnings = []
        for index, (a, b) in enumerate(zip(assets["v"], resources["v"], strict=True)):
            if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not comp.is_zero(a - b):
                warnings.append({
                    "type": "unbalanced",
                    "level": "danger",
                    "column": index,
                    "message": self.env._(
                        "Total assets differ from liabilities + equity by %(amount)s (%(period)s). "
                        "Check entries posted on off-balance or unclassified accounts.",
                        amount=format_amount(self.env, a - b, comp.currency),
                        period=comp.column_groups[index]["label"] if index < len(comp.column_groups) else "",
                    ),
                })
        return warnings
