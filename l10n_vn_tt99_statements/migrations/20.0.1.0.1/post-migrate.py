# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""F-06: payments on 335 (accrued expenses) and 242 (prepaid expenses) are payments for services (02);
only the accounts with the borrowing tag of the company are interest paid (04).

The shared mapping is ``noupdate``: rules still on 04 are moved to 02, a rule changed by the user is kept.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in ("vn_cashflow_map_024", "vn_cashflow_map_026"):
        rule = env.ref(f"l10n_vn_tt99_statements.{xmlid}", raise_if_not_found=False)
        if rule and rule.line_code == "04":
            rule.line_code = "02"
