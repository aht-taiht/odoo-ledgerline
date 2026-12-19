==================
Ledgerline Reports
==================

Fast General Ledger and Trial Balance for Odoo 20 Community, computed on the
``account.report`` definitions of Odoo (no parallel report model).

Highlights
==========

* One database scan for every period and comparison column.
* Journal items load page by page (keyset pagination): opening an account with
  hundreds of thousands of lines shows the first page immediately, with an exact
  running balance on every page.
* Search runs on every journal item of the period, not only on loaded lines.
* Figures are reused while the ledger has not changed, always shown with the
  time they were computed ("Up to date · computed 09:41").
* Keyboard first: arrows, Enter, ``/``, ``?``; ARIA treegrid.

Requirements
============

* PostgreSQL 16 or later (required by Odoo 20).
* The ``unaccent`` extension is optional: when present, search ignores accents.

For developers
==============

* Reports are ``account.report`` records with the ``ledgerline_handler`` field set to
  an AbstractModel inheriting ``ledgerline.report.handler``. See the hooks of that
  model to add a report without changing the engine.
* Cached figures are invalidated by ORM writes on journal entries, reconciliations,
  manual report values and accounts. A module writing journal items with raw SQL
  must call ``env["ledgerline.ledger.change"].ledgerline_mark_ledger_changed(company_ids)``;
  otherwise cached figures expire after 24 hours or on *Refresh*.
