# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from . import models
from . import handlers


def uninstall_hook(env):
    """Detach the demo company from the module before its data is removed.

    The demo data makes the demo company the default company of the admin and demo users
    (``res.users.company_id`` is a restricted foreign key) and loads a chart of accounts, so
    the company owns journals and entries that are not module data. Users go back to the main
    company and the company is kept as an ordinary company instead of failing to be deleted.
    """
    detach_demo_company(env, "ledgerline_reports", "company_ledgerline_demo")


def detach_demo_company(env, module, company_xmlid):
    demo_company = env.ref(f"{module}.{company_xmlid}", raise_if_not_found=False)
    main_company = env.ref("base.main_company", raise_if_not_found=False)
    if not demo_company or not main_company:
        return
    users = env["res.users"].with_context(active_test=False).search([("company_id", "=", demo_company.id)])
    users.write({"company_id": main_company.id, "company_ids": [Command.link(main_company.id)]})
    # The company is kept, so are its chart and partner: journals created while loading the chart
    # point at the demo accounts, and the company points at its partner. Dropping their external
    # ids keeps them out of the module's deletion (the other demo records are still removed).
    accounts = env["account.account"].with_context(active_test=False).search([("company_ids", "in", demo_company.id)])
    env["ir.model.data"].search([
        ("module", "=", module),
        "|", "|",
        "&", ("model", "=", "res.company"), ("res_id", "=", demo_company.id),
        "&", ("model", "=", "res.partner"), ("res_id", "=", demo_company.partner_id.id),
        "&", ("model", "=", "account.account"), ("res_id", "in", accounts.ids),
    ]).unlink()
