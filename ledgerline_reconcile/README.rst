================================
Ledgerline Bank Reconciliation
================================

Bank reconciliation for Odoo 20 Community, built on the reconciliation engine Odoo already
has (``reconcile()`` and *Undo reconciliation*): no reconciliation tables are written directly.

Highlights
==========

* Invoicing › Bank › Reconcile: two-pane workspace. The best match is pre-selected; press
  Enter to validate and move to the next transaction. Match open items, Post to account
  (several lines, taxes, analytics), Receivable / Payable, Apply model.
* Differences: write-off (with taxes), partial, keep open, early payment discount; exchange
  differences are booked by Odoo. Entry preview before validating; Undo from the notification.
* Auto-match every night, after each import and on demand: partner from bank account or name,
  pending payments, invoice numbers in the label with matching-rule tolerances, automatic
  reconciliation models; the rest is stored as a suggestion shown at once. Batches with a
  savepoint per transaction, run log with errors.
* Import CSV / Excel statements: encoding, delimiter, header row, date and number formats are
  detected; column mapping saved per journal; duplicates skipped; running balance checked.
  Drop a file on the bank card of the dashboard to start.
* Statements and transactions lists, lock dates respected, keyboard shortcuts (``?``),
  works on a phone.

Access rights
=============

* Basic and Full Accounting users reconcile, import and run auto-match.
* Read-only accountants see the workspace without the Validate button.
* Accounting administrators configure auto-match (Settings › Ledgerline — Bank Reconciliation).

Do not install together with another bank reconciliation app (both would rewrite the suspense
items of bank transactions).
