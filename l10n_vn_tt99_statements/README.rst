==========================================
Vietnam - TT99 Financial Statements
==========================================

Vietnamese financial statements for Ledgerline Reports, following Circular
99/2025/TT-BTC of the Ministry of Finance (forms B01-DN, B02-DN, B03-DN, B09-DN) and the
chart of accounts of the Odoo ``l10n_vn`` localization. This module replaces ``ledgerline_l10n_vn``
(renamed with version 20.0.2.0.0; it was never released).

Installs automatically when ``ledgerline_reports``, ``l10n_vn`` and ``l10n_vn_tt99_core`` are installed.
The reports are in the menu TT99 > Financial reports.

Contents
========

* B01-DN Statement of Financial Position (current and opening columns, indicator codes).
* B02-DN Income Statement (current year and previous year; closing entries of 911 are left out).
* B03-DN Cash Flow Statement, direct method and indirect method (variant of the same report),
  driven by an editable cash flow mapping table (Settings > Accounting > Ledgerline - Vietnam).
* B09-DN Notes to the Financial Statements: the notes whose figures come from the ledger (cash, inventories, fixed
  assets, receivables, liabilities, taxes, equity, income and costs), each adding up to the lines of B01-DN or B02-DN
  it details (screen warning otherwise); the policies are the ones entered in the settings.
* Trial balance of accounts with dual-side accounts (131, 331, 1388...) split by partner.
* Statutory print layout (serif font, framed table, numbered columns, signature blocks) for the
  reports above and for the 01/GTGT VAT return of ``l10n_vn``.
* Vietnamese translation (``i18n/vi.po``) of every form name and indicator.

Items that need review (ĐK-2)
=============================

The indicator codes, names and account formulas were prepared from secondary sources and from the
account structure of ``l10n_vn``. They have **not** been checked against the official text of Circular
99/2025/TT-BTC and **must be reviewed by a Vietnamese chief accountant before release**. This module
does not claim that its output is legally compliant.

Open points:

* A-VN-1: Odoo accounts 1121 (bank transit) is kept out of cash and shown in 165 / 320;
  1131 and 1132 are counted as cash.
* A-VN-2: accounts with the same name for short and long term (1531/1532, 1541/1542, 2441/2442,
  3441/3442) are mapped to the short-term indicator or to 135/215/320/338 as noted in the specification.
* A-VN-3: the result of the classes 5 to 8 not yet closed is shown in 420a / 420b so that the statement balances.
* Indicators 124, 273: no matching account in ``l10n_vn`` (shown as 0).
* Indicator 123 / 135 / 215 / 274 / 125 / 126: choice of account list (short-term loans, other investments).
* Indicator 320, 333, 338, 321, 411b: lists of accounts to confirm.
* B02: indicator 01 (treatment of direct reductions on 511), 02 (special consumption / export taxes),
  21 (disposal of investment property), 24 (borrowing costs: use the account tag of the settings).
* B03: default counterpart accounts of every cash flow code (full mapping table, editable), codes 04, 06, 12, 14
  (borrowing costs), 05 / 04 adjustments of the indirect method.
* Form numbers and legal reference line printed on the statements; trial balance title without form number.
* Interim statements (B01b/B02b/B03b) and B01-DNKLT are not provided.

Limits
======

* Comparison with other periods is not offered on B01-DN (the opening column is always shown).
* Codes 70 and 71 of B02 (earnings per share) are values typed in the report.
