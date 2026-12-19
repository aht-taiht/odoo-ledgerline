====================
Ledgerline Deferrals
====================

Spread prepaid expenses and deferred revenue over the periods they cover, in
Odoo 20 Community.

What it does
============

* Add a **Start Date** and **End Date** on bill or invoice lines (the columns
  appear once *Settings › Accounting › Ledgerline — Deferrals* is enabled).
* On validation, Ledgerline creates one deferral entry that moves the line to
  the prepaid expense or deferred revenue account, plus one recognition entry
  per period. Future entries are left as drafts that Community posts on their
  date (the standard *Auto-post draft entries* cron).
* Days, Months and Full months computations, monthly, quarterly or yearly
  periods, with the rounding absorbed by the last period.
* Reset the document to draft (or cancel it) and the deferral entries are
  removed, cancelled or reversed following the Community rules for locked and
  hashed periods.
* A credit note copies the dates of the original line and gets its own reverse
  schedule; it never rewrites the schedule of the original document.
* **Deferred Expense** and **Deferred Revenue** reports show Total, Before,
  Current period and Later per account and document, with a banner when the
  entries differ from the schedule.
* Manual mode: generate one grouped period-end entry (and its first-day
  reversal) from the report with **Generate entries**.

Notes
=====

* Deferral entries are normal journal entries in the company currency. They
  carry no taxes and keep the analytic distribution of the invoice line.
* Background generation runs as OdooBot through the
  *Ledgerline: generate deferral entries* cron. Keep the Community
  *Auto-post draft entries* cron enabled if you want future recognition
  entries to be posted automatically on their date.
* Do not install another deferral application in the same database: two
  schedules would post twice.
* Uninstalling removes the columns and the link between documents and entries;
  the entries themselves remain valid journal entries and continue to post on
  their date. Reset documents that are still deferred before uninstalling.

License: LGPL-3.
