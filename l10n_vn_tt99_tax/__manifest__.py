# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
{
    "name": "Vietnam - TT99 Tax Reports (Ledgerline)",
    "version": "20.0.1.0.0",
    "category": "Accounting/Localizations",
    "summary": "VAT invoice listing, corporate income tax (provisional and final) and personal income tax withheld, from the ledger",
    "author": "Ledgerline",
    "website": "https://www.innovasol.tech",
    "support": "support@innovasol.tech",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "USD",
    "depends": ["l10n_vn_tt99_statements"],
    "data": [
        "data/reports/tax_reports.xml",
        "data/reports/vat_listing.xml",
        "views/tax_actions_menus.xml",
        "views/res_config_settings_views.xml",
    ],
    "images": ["static/description/banner.png"],
    "installable": True,
    "application": False,
}
