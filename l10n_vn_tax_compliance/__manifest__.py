# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
{
    "name": "Vietnam - Tax Compliance (Ledgerline)",
    "version": "20.0.1.0.0",
    "category": "Accounting/Localizations",
    "summary": "VAT declaration lines for the tax authority and the business license fee register (Circular 99/2025/TT-BTC)",
    "author": "Ledgerline",
    "website": "https://www.innovasol.tech",
    "support": "support@innovasol.tech",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "USD",
    "depends": ["l10n_vn_tt99_tax"],
    "data": [
        "security/ir.access.csv",
        "views/vat_declaration_views.xml",
        "views/license_fee_views.xml",
        "views/menuitems.xml",
    ],
    "images": ["static/description/banner.png"],
    "installable": True,
    "application": False,
}
