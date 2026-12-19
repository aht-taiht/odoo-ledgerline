# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import logging

from odoo.tests import TransactionCase, tagged

_logger = logging.getLogger(__name__)


@tagged("post_install", "-at_install", "ledgerline_l10n")
class TestL10nSweep(TransactionCase):
    """BR-RE-01, AC-G-EN-1 (K5): every account.report installed in the database
    computes without server error; flagged cells are logged for QA statistics.

    Run on a database with the localisations to sweep installed, e.g.
    ``--test-tags /ledgerline_reports:TestL10nSweep``.
    """

    def test_every_report_computes(self):
        reports = self.env["account.report"].with_context(active_test=False).search([])
        failures = []
        flagged = 0
        for report in reports:
            options = {"period": {"preset": "custom", "date_from": "2026-01-01", "date_to": "2026-03-31"}}
            if report.filter_period_comparison:
                options["comparison"] = {"mode": "previous", "count": 1}
            try:
                with self.env.cr.savepoint():
                    payload = report.ledgerline_get_report(options)
                flagged += payload.get("flag_count", 0)
                if payload.get("flag_count"):
                    kinds = sorted({f[0] for line in payload["lines"] for fl in (line.get("fl") or {}).values() for f in fl})
                    _logger.info("Ledgerline l10n sweep: %s: %s flagged cells %s",
                                 report.display_name, payload["flag_count"], kinds)
                if payload.get("cancelled"):
                    failures.append((report.display_name, "cancelled"))
            except Exception as error:  # noqa: BLE001 - collect every failure
                failures.append((report.display_name, repr(error)))
        _logger.info("Ledgerline l10n sweep: %s reports, %s flagged cells, %s failures",
                     len(reports), flagged, len(failures))
        self.assertFalse(failures, failures)
