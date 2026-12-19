# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import HttpCase, tagged

from .common import D, LedgerlineClosingCommon


@tagged("post_install", "-at_install")
class TestLockDatesTour(LedgerlineClosingCommon, HttpCase):

    def test_lock_dates_tour(self):
        """S-12 in the browser: new Global date → pre-lock checks → Save disabled with the reason."""
        self._statement_line(D(2025, 10, 15))
        self.start_tour("/odoo/ledgerline-lock-dates", "ledgerline_lock_dates_tour", login=self.manager.login)
