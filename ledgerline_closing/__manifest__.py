# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
{
    "name": "Ledgerline Lock Dates",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Period closing for Odoo Community: lock dates screen, pre-lock checks and lock exceptions with a reason",
    "author": "Ledgerline",
    "website": "https://www.innovasol.tech",
    "support": "support@innovasol.tech",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "USD",
    "depends": ["account"],
    "excludes": ["account_accountant"],
    "data": [
        "security/ir.access.csv",
        "views/lock_exception_views.xml",
        "views/lock_date_views.xml",
        "views/ledgerline_closing_menus.xml",
    ],
    "assets": {
        "web.assets_tests": [
            "ledgerline_closing/static/tests/tours/**/*",
        ],
    },
    "images": ["static/description/banner.png"],
    "installable": True,
    "application": False,
}
