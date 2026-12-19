# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
{
    "name": "Vietnam - TT99 Period Closing (Ledgerline)",
    "version": "20.0.1.0.0",
    "category": "Accounting/Localizations",
    "summary": "Vietnam checks before locking a year and the closing entries to 911 and 4212 (Circular 99/2025/TT-BTC)",
    "author": "Ledgerline",
    "website": "https://www.innovasol.tech",
    "support": "support@innovasol.tech",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "USD",
    "depends": ["ledgerline_closing", "l10n_vn_tt99_statements", "l10n_vn_tt99_core"],
    "auto_install": True,
    "data": [
        "security/ir.access.csv",
        "views/closing_wizard_views.xml",
        "views/retained_transfer_wizard_views.xml",
    ],
    "images": ["static/description/banner.png"],
    "installable": True,
    "application": False,
}
