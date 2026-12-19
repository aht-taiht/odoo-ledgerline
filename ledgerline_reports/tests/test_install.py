# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged


@tagged("at_install", "-post_install")
class TestInstallDefaults(TransactionCase):
    """K-05 / BR-CA-04: the shared cache is on by default, also for the
    companies that existed before the module was installed."""

    def test_existing_companies_have_cache_enabled(self):
        companies = self.env["res.company"].with_context(active_test=False).search([])
        self.assertTrue(companies)
        self.assertEqual(set(companies.mapped("ledgerline_cache_enabled")), {True})
        self.assertEqual(set(companies.mapped("ledgerline_export_threshold")), {5000})
        self.assertEqual(set(companies.mapped("ledgerline_aging_interval")), {30})

    def test_new_company_has_cache_enabled(self):
        company = self.env["res.company"].create({"name": "LL new company"})
        self.assertTrue(company.ledgerline_cache_enabled)
