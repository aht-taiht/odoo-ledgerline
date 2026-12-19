from odoo import Command
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestTaxComplianceMultiCompany(TransactionCase):
    """Tờ khai GTGT (kèm dòng) và lệ phí môn bài của công ty khác không lộ."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'Tax Company B'})
        cls.user_a = new_test_user(
            cls.env, login='tax_compliance_user_a', groups='account.group_account_manager',
            company_id=cls.company_a.id, company_ids=[Command.set(cls.company_a.ids)])

    def _visible_to_a(self, records):
        return self.env[records._name].with_user(self.user_a).with_context(
            allowed_company_ids=self.company_a.ids).search([('id', 'in', records.ids)])

    def test_vat_declarations_and_lines_of_another_company_are_hidden(self):
        Declaration = self.env['l10n_vn_tax_compliance.vat_declaration']
        own_a = Declaration.create({'name': 'A', 'period': '01/2026', 'company_id': self.company_a.id})
        own_b = Declaration.create({'name': 'B', 'period': '01/2026', 'company_id': self.company_b.id})
        Line = self.env['l10n_vn_tax_compliance.vat_declaration_line']
        line_a = Line.create({'declaration_id': own_a.id, 'product_name': 'x', 'total_amount': 100})
        line_b = Line.create({'declaration_id': own_b.id, 'product_name': 'x', 'total_amount': 100})
        self.assertEqual(self._visible_to_a(own_a | own_b), own_a)
        self.assertEqual(self._visible_to_a(line_a | line_b), line_a)

    def test_license_fees_of_another_company_are_hidden(self):
        Fee = self.env['l10n_vn_tax_compliance.license_fee']
        own_a = Fee.create({'name': 'A', 'year': 2025, 'amount': 1, 'company_id': self.company_a.id})
        own_b = Fee.create({'name': 'B', 'year': 2025, 'amount': 1, 'company_id': self.company_b.id})
        self.assertEqual(self._visible_to_a(own_a | own_b), own_a)
