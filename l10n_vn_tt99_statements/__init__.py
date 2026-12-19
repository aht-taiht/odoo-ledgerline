# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.addons.ledgerline_reports import detach_demo_company

from . import handlers, models


def uninstall_hook(env):
    """Detach the demo company, then give the VAT return 01/GTGT back to the handler it had before this module."""
    report = env.ref("l10n_vn.form_01_gtgt_report", raise_if_not_found=False)
    if report and report.ledgerline_handler == "ledgerline.handler.vn.tax":
        report.ledgerline_handler = False
    _detach_demo_borrowing_tag(env)
    detach_demo_company(env, "l10n_vn_tt99_statements", "company_saigon")


def _detach_demo_borrowing_tag(env):
    """Detach the demo tag "Borrowing costs" before the records of the module are deleted.

    The tag is a record of this module, but the accounts it is attached to belong to the chart
    of accounts of ``l10n_vn`` and are kept when the module is removed, so the links have to be
    removed first.
    """
    tag = env.ref("l10n_vn_tt99_statements.vn_tag_borrowing_costs", raise_if_not_found=False)
    if not tag:
        return
    env["res.company"].search([("ledgerline_vn_borrowing_tag_id", "=", tag.id)]).write(
        {"ledgerline_vn_borrowing_tag_id": False})
    env["account.account"].with_context(active_test=False).search(
        [("tag_ids", "in", tag.ids)]).write({"tag_ids": [(3, tag.id)]})
