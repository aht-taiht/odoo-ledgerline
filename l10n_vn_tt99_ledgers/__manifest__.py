# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
{
    "name": "Vietnam - TT99 Ledgers (Ledgerline)",
    "version": "20.0.1.0.0",
    "category": "Accounting/Localizations",
    "summary": "Vietnamese accounting books S-series (Circular 99/2025/TT-BTC) with counterpart accounts, paged and printable",
    "author": "RobertHoang",
    "maintainer": "RobertHoang",
    "website": "https://innovasol.tech",
    "support": "support@innovasol.tech",
    "live_test_url": "https://odoo20.innovasol.tech",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "USD",
    "depends": ["ledgerline_reports", "l10n_vn_tt99_statements", "l10n_vn_tt99_counterpart"],
    "data": [
        "data/reports/ledgers.xml",
        "views/ledgers_actions_menus.xml",
        "views/res_config_settings_views.xml",
    ],
    "images": ["static/description/banner.gif"],
    "installable": True,
    "application": False,
}
