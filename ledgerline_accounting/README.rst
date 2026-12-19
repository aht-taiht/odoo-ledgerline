========================
Ledgerline Accounting
========================

One install for the Ledgerline accounting suite on Odoo 20: financial
reports, bank reconciliation, period closing and deferrals. The screens are
added to the standard Accounting menus; there is no second accounting app to
learn.

This module contains no business models. It is the bundle that installs and
configures the four component modules:

* ``ledgerline_reports`` -- balance sheet, profit and loss, cash flow, general
  ledger, trial balance, journal report, partner ledger, aged receivable and
  payable, tax reports, the bank reconciliation report, and CSV/Excel/PDF
  exports in the background.
* ``ledgerline_reconcile`` -- a keyboard-first bank reconciliation workspace,
  automatic matches in batches, and CSV/Excel statement import.
* ``ledgerline_closing`` -- the five lock dates on one screen, pre-lock checks,
  and lock exceptions with a reason.
* ``ledgerline_deferral`` -- prepaid expenses and deferred revenue spread over
  the periods they cover.

When the Vietnamese localization (``l10n_vn``) is installed, the separate
``l10n_vn_tt99_statements`` module is installed automatically and adds B01-DN,
B02-DN, B03-DN, the trial balance of accounts and the statutory print layout.

What the bundle changes
=======================

* **Accounting administrators get Full Accounting.** The group
  ``account.group_account_manager`` implies
  ``account.group_account_user`` while the bundle is installed, so every
  report, reconciliation and closing screen is available to administrators
  without extra group setup. Existing users get the additional rights
  immediately.
* **The root menu is renamed.** ``Accounting`` (Vietnamese: ``Kế toán``)
  replaces ``Invoicing`` at the top of the menu. Component modules installed
  without this bundle leave the original label untouched.

Installation
============

Install *Ledgerline Accounting* from Apps. The four component modules are
installed with it. Do not install the component modules separately unless you
only need one of them; in that case they keep the standard menu label and do
not change the accounting groups.

A cron worker is required for background exports. PostgreSQL 16 or later is
recommended.

Uninstalling the bundle
=======================

Uninstalling removes the group implication and restores the original
``Invoicing`` / ``Hóa đơn`` menu label. It does **not** delete the Odoo
groups, and it does not modify group assignments already made on individual
users. Users who had Full Accounting only through the bundle lose that
effective access when the implication is removed; assign Full Accounting
explicitly to users who must keep it.

Uninstalling the bundle does not uninstall its component modules, and the
entries, reconciliations, statements and lock exceptions created with
Ledgerline are standard Odoo records and stay in place.

License
=======

LGPL-3. See the LICENSE file.
