# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.addons.l10n_vn_tt99_statements.tests.common import M, VnCommon  # noqa: F401


class TaxCommon(VnCommon):
    def tax_report(self, xmlid):
        return self.env.ref(f"l10n_vn_tt99_tax.{xmlid}")

    def payload(self, report, options):
        report = report if hasattr(report, "ledgerline_get_report") else self.tax_report(report)
        self.company.ledgerline_cache_enabled = False
        return report.ledgerline_get_report(options)

    @staticmethod
    def group(payload, code):
        return next(line for line in payload["lines"] if line.get("code") == code)
