# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
{
    "name": "Ledgerline Bank Reconciliation",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Bank reconciliation for Odoo Community: keyboard-first workspace, auto-match in batches and CSV/Excel statement import",
    "author": "Ledgerline",
    "website": "https://www.innovasol.tech",
    "support": "support@innovasol.tech",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "USD",
    "depends": ["account", "ledgerline_reports"],
    "excludes": ["account_accountant"],
    "external_dependencies": {"python": ["openpyxl"]},
    "data": [
        "security/ir.access.csv",
        "data/ir_cron_data.xml",
        "views/ledgerline_reconcile_actions.xml",
        "views/bank_statement_line_views.xml",
        "views/bank_statement_views.xml",
        "views/import_mapping_views.xml",
        "views/automatch_run_views.xml",
        "wizard/ledgerline_statement_import_views.xml",
        "views/account_journal_dashboard_views.xml",
        "views/reconcile_items_views.xml",
        "views/res_config_settings_views.xml",
        "views/ledgerline_reconcile_menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "ledgerline_reconcile/static/src/**/*",
        ],
        "web.assets_unit_tests": [
            "ledgerline_reconcile/static/tests/**/*",
            ("remove", "ledgerline_reconcile/static/tests/tours/**/*"),
        ],
        "web.assets_tests": [
            "ledgerline_reconcile/static/tests/tours/**/*",
        ],
    },
    "demo": [
        "demo/ledgerline_reconcile_demo.xml",
    ],
    "uninstall_hook": "uninstall_hook",
    "images": ["static/description/banner.png"],
    "installable": True,
    "application": False,
}
