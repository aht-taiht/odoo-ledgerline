# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Plain-Python services shared by the bank workspace, auto-match and (later) Reconcile Items.

They only call public Community APIs (``reconcile()``, ``action_undo_reconciliation``, the tax
engine, lock-date helpers) and never write the reconciliation tables directly (ADR-B2).
"""
