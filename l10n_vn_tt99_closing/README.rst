==================================
Vietnam - TT99 Period Closing
==================================

Joins ``ledgerline_closing`` (lock dates) with the Vietnamese statements. It installs itself when both are installed.

Before a lock date moves forward
================================

The pre-lock checks of Ledgerline get four more rows for a company on the Vietnam chart. They are warnings: locking stays allowed.

* **Closing entries to 911** — on the last day of the fiscal year, income and expense accounts (511, 515, 521, 632, 635, 641, 642, 711, 811, 821) and 911 must be at zero.
* **Statement of financial position** — total assets (280) equal total resources (440) at the lock date.
* **Accounts outside the statement** — every account with a balance is read by a line of B01-DN.
* **Retained earnings 4212 / 4211** — the profit of previous years left on 4212 is moved to 4211.

End-of-period closing entries
=============================

*Accounting > Accounting > Closing Entries to 911* (Accountant). Choose a period (previous month by default), review the accounts and the
result, then post. One entry is posted: the revenue deductions (521) first go to 511 (Appendix II of TT99), then each account against 911
(one 911 line per account), then the result of 911 to 4212 (credit when profit, debit when loss). Closing again finds nothing left to close. The income statement B02-DN does not change, because it leaves the
closing entries out.

Production cost accounts (621, 622, 623, 627, 631) are not closed here: they go through 154 and 632 first.

If the closing date is locked the wizard refuses (Odoo would otherwise move the entry to the next open day).

Start of the year: 4212 to 4211
===============================

*Accounting > Accounting > Profit of Previous Years to 4211* (Accountant) posts Debit 4212 / Credit 4211 for the profit of
the previous years still on 4212 (the reverse for a loss), dated the first day of the fiscal year by default. It moves only
what 4212 held at the end of the previous year less what was already moved since, so it can be run again safely.
