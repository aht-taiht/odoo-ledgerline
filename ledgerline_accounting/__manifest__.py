# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
{
    "name": "Ledgerline Accounting",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Financial reports, bank reconciliation, period closing and deferrals for Odoo Accounting, in one bundle",
    "author": "Ledgerline",
    "website": "https://www.innovasol.tech",
    "support": "support@innovasol.tech",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "USD",
    "depends": [
        "ledgerline_reports",
        "ledgerline_reconcile",
        "ledgerline_closing",
        "ledgerline_deferral",
    ],
    "excludes": ["account_accountant"],
    "images": ["static/description/banner.png"],
    "demo": [
        "demo/ledgerline_accounting_demo.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "application": True,
}
