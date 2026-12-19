==============================================
Vietnam Accounting TT99 for Community
==============================================

One install for Vietnamese accounting on Odoo Community (Circular 99/2025/TT-BTC). It contains no models of its own: it installs the
modules below and nothing from Enterprise.

Financial statements and books
==============================

* ``l10n_vn_tt99_statements`` -- B01-DN, B02-DN, B03-DN (direct and indirect), notes B09-DN, trial balance of accounts, statutory print layout.
* ``l10n_vn_tt99_ledgers`` -- the 13 books S-series with counterpart accounts, paged, printable.
* ``l10n_vn_tt99_stock_ledgers`` -- inventory ledger by product, from the valued stock moves.

Tax
===

* ``l10n_vn_tt99_tax`` -- VAT invoice listing, corporate income tax (provisional and final) and personal income tax withheld.
* ``l10n_vn_tax_compliance`` -- VAT return lines and the business license fee register.
* ``l10n_vn_pit`` -- personal income tax brackets and family deductions by date.

Closing, reconciliation and documents
=====================================

* ``l10n_vn_tt99_closing`` -- Vietnam checks before a lock date, and the closing entries to 911 and 4212.
* ``ledgerline_accounting`` -- bank reconciliation (it reads Vietnamese statement files), lock dates, deferrals, and the base reports.
* ``l10n_vn_tt99_documents`` -- receipt and payment vouchers, warehouse slips, payroll sheet.
* ``l10n_vn_tt99_core``, ``l10n_vn_tt99_counterpart``, ``l10n_vn_tt99_migration`` -- menu and groups, counterpart pairs, TT200 to TT99 balances.

Not in this version
===================

* Retail price method (``l10n_vn_retail_method``) and the fixed asset documents (they need ``account_asset`` of Enterprise) are not ported to Odoo 20.
* Personal income tax by employee needs payroll (Enterprise); the withheld tax is read from the ledger.
* No file for the tax authority (HTKK / eTax) is generated.
