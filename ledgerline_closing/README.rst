=====================
Ledgerline Lock Dates
=====================

Period closing screen for Odoo 20 Community, built on the lock dates and lock
exceptions that Odoo already has (no new locking logic).

Highlights
==========

* Accounting › Closing › Lock Dates: the five lock dates (Sales, Purchases, Tax return,
  Global, Hard lock) on one screen, with who changed each one last.
* Pre-lock checks for the dates you type: draft entries, unreconciled bank transactions,
  entries to review. Each check opens the matching list. Save stays disabled, with the
  reason, while something would block the lock.
* Hard lock: you type the date again to confirm; it can never be moved back.
* Moving a lock date back proposes a temporary exception first; a permanent change
  needs a reason, kept in the company history.
* Lock exceptions with a mandatory reason, for one user, yourself or everyone, for
  1 hour, 1 day, 1 week, until a date or with no end. The user is notified.
* Accounting › Closing › Lock Exceptions: Active / Expired / Revoked, Revoke, Audit trail.

Access rights
=============

* Accounting administrators change lock dates and manage exceptions.
* Read-only accountants see the screen and the checks.
