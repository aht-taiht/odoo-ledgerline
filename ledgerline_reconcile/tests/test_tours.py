# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import HttpCase, tagged

from .common import D, LedgerlineReconcileCommon


@tagged("post_install", "-at_install")
class TestBankReconcileTour(LedgerlineReconcileCommon, HttpCase):

    def test_workspace_tour(self):
        """UC-23, NFR-U-09: ↓/Enter on suggestions, write-off, Undo from the notification."""
        self.accountant.group_ids |= self.env.ref("account.group_account_manager")
        self.expense.name = "LLTOUR expense"
        inv_a = self._invoice(100.0, day=D(2026, 10, 1))
        inv_b = self._invoice(200.0, day=D(2026, 10, 1))
        inv_c = self._invoice(300.0, day=D(2026, 10, 1))
        self._st_line(100.0, label=f"LLTOUR-A {inv_a.name}", day=D(2026, 10, 10))
        self._st_line(200.0, label=f"LLTOUR-B {inv_b.name}", day=D(2026, 10, 11))
        self._st_line(290.0, label=f"LLTOUR-C {inv_c.name}", day=D(2026, 10, 12))
        self.start_tour("/odoo/ledgerline-bank-reconcile",
                        "ledgerline_bank_reconcile_tour", login=self.accountant.login)


@tagged("post_install", "-at_install")
class TestWorkspaceUnit(HttpCase):

    def test_workspace_model_hoot(self):
        """Client core of S-04 (instructions, navigation, grouping) — Hoot unit tests."""
        from odoo.addons.web.tests.test_js import HootCommon, unit_test_error_checker

        module_hash = HootCommon._generate_hash(self, "@ledgerline_reconcile")
        self.browser_js(
            f"/web/tests?headless&loglevel=2&preset=desktop&timeout=15000&id={module_hash}", "", "",
            login="admin", timeout=600, success_signal="[HOOT] Test suite succeeded",
            error_checker=unit_test_error_checker,
        )
