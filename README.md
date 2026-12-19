# Ledgerline — accounting and Vietnamese accounting (Circular 99) for Odoo 20 Community

Free modules for Odoo 20 Community, published on the Odoo Apps Store. Each folder is one module.

## Ledgerline

| Module | What it does |
|---|---|
| `ledgerline_accounting` | Bundle: installs the four Ledgerline modules and renames the Accounting menu |
| `ledgerline_reports` | Balance sheet, profit and loss, cash flow, general ledger, trial balance, journal, partner ledger, aged balances, tax reports, background CSV/Excel/PDF exports |
| `ledgerline_reconcile` | Bank reconciliation workspace, automatic matches in batches, CSV/Excel statement import |
| `ledgerline_closing` | The five lock dates on one screen, pre-lock checks, lock exceptions with a reason |
| `ledgerline_deferral` | Prepaid expenses and deferred revenue spread over the periods they cover |

## Vietnam (Circular 99/2025/TT-BTC)

| Module | What it does |
|---|---|
| `l10n_vn_tt99_accounting` | Bundle: one install for Vietnamese accounting on Community |
| `l10n_vn_tt99_statements` | B01-DN, B02-DN, B03-DN (direct and indirect), notes B09-DN, trial balance of accounts, statutory print layout |
| `l10n_vn_tt99_ledgers` | The S-series books of Appendix III with counterpart accounts |
| `l10n_vn_tt99_stock_ledgers` | Inventory ledger by product (form S11-DN) |
| `l10n_vn_tt99_tax` | VAT invoice listing, provisional and final corporate income tax, personal income tax withheld |
| `l10n_vn_tax_compliance` | VAT declaration lines and the business license fee register |
| `l10n_vn_tt99_closing` | Vietnamese checks before a lock date, closing entries to 911 and 4212, 4212 to 4211 at the start of the year |

The Vietnamese modules also need the free modules `l10n_vn_tt99_core`, `l10n_vn_tt99_counterpart`,
`l10n_vn_tt99_migration`, `l10n_vn_pit` and `l10n_vn_tt99_documents` (repository `odoo-Accounting-VN`).
They follow the text of Circular 99/2025/TT-BTC as published by third parties; have your setup reviewed by a
Vietnamese chief accountant before you file a statement or a tax return.

Requirements: Odoo 20 Community, PostgreSQL 16 or later. A cron worker is needed for background exports.

License: LGPL-3. Support: support@innovasol.tech
