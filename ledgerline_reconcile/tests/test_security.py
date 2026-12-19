# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import D, LedgerlineReconcileCommon


@tagged("post_install", "-at_install")
class TestSecurity(LedgerlineReconcileCommon):
    """BR-SEC-01..03, AC-G-SEC-1, BR-MC: groups and companies."""

    def test_menus_by_group(self):
        menu_bank = self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_bank")
        menu_import = self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_import")
        menu_config = self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_config")

        def visible(user):
            return self.env["ir.ui.menu"].with_user(user)._visible_menu_ids()

        self.assertNotIn(menu_bank.id, visible(self.invoicing))
        self.assertIn(menu_bank.id, visible(self.basic))
        self.assertIn(menu_import.id, visible(self.basic))
        self.assertIn(menu_bank.id, visible(self.readonly))
        self.assertNotIn(menu_import.id, visible(self.readonly))
        self.assertNotIn(menu_config.id, visible(self.accountant))

    def test_basic_reconciles_readonly_cannot(self):
        invoice = self._invoice(100.0)
        st_line = self._st_line(100.0)
        aml = self._term_line(invoice)
        detail = st_line.with_user(self.readonly).ledgerline_get_detail()
        self.assertFalse(detail["can_edit"])
        with self.assertRaises(AccessError):
            st_line.with_user(self.readonly).ledgerline_validate([{"type": "aml", "aml_id": aml.id}])
        with self.assertRaises(AccessError):
            st_line.with_user(self.invoicing).ledgerline_validate([{"type": "aml", "aml_id": aml.id}])
        st_line.with_user(self.basic).ledgerline_validate([{"type": "aml", "aml_id": aml.id}])
        self.assertTrue(st_line.is_reconciled)
        st_line.with_user(self.basic).ledgerline_undo()
        self.assertFalse(st_line.is_reconciled)

    def test_basic_cannot_start_a_run_for_someone_else(self):
        """A run works with the rights of its user: starting one for another user would act as them."""
        with self.assertRaises(AccessError):
            self.env["ledgerline.automatch.run"].with_user(self.basic).create(
                {"company_id": self.company.id, "trigger": "manual", "user_id": self.accountant.id})

    def test_basic_cannot_start_a_run_without_user(self):
        """A run without a user is processed as the system (superuser)."""
        with self.assertRaises(AccessError):
            self.env["ledgerline.automatch.run"].with_user(self.basic).create(
                {"company_id": self.company.id, "trigger": "manual", "user_id": False})

    def test_basic_cannot_start_a_scheduled_run(self):
        with self.assertRaises(AccessError):
            self.env["ledgerline.automatch.run"].with_user(self.basic).create(
                {"company_id": self.company.id, "trigger": "cron"})

    def test_run_user_and_trigger_cannot_be_changed(self):
        res = self.env["account.bank.statement.line"].with_user(self.basic).ledgerline_run_automatch(self.bank.ids)
        run = self.env["ledgerline.automatch.run"].browse(res["run_id"])
        self.assertFalse(self.env.su)
        with self.assertRaises(AccessError):
            run.write({"user_id": self.accountant.id})
        with self.assertRaises(AccessError):
            run.write({"trigger": "cron"})

    def test_basic_runs_automatch_and_imports(self):
        res = self.env["account.bank.statement.line"].with_user(self.basic).ledgerline_run_automatch(self.bank.ids)
        run = self.env["ledgerline.automatch.run"].browse(res["run_id"])
        self.assertEqual(run.user_id, self.basic)
        with self.assertRaises(AccessError):
            self.env["ledgerline.statement.import"].with_user(self.readonly).create({"journal_id": self.bank.id})
        with self.assertRaises(AccessError):
            self.env["ledgerline.import.mapping"].with_user(self.basic).create(
                {"name": "x", "column_map": {"date": "D", "label": "L", "amount": "A"}}).unlink()

    def test_multi_company(self):
        other = self.setup_other_company(name="Other Co")
        other_bank = other["default_journal_bank"]
        st_other = self.env["account.bank.statement.line"].with_company(other["company"]).create({
            "journal_id": other_bank.id, "date": D(2026, 10, 1), "payment_ref": "OTHER", "amount": 5.0,
        })
        run = self.env["ledgerline.automatch.run"].with_company(other["company"]).create(
            {"company_id": other["company"].id, "trigger": "manual"})
        StLine = self.env["account.bank.statement.line"].with_user(self.accountant)
        rows = StLine.ledgerline_workspace_load([("payment_ref", "=", "OTHER")])["rows"]
        self.assertFalse(rows)
        self.assertFalse(self.env["ledgerline.automatch.run"].with_user(self.accountant).search([("id", "=", run.id)]))
        journals = StLine.ledgerline_workspace_info()["journals"]
        self.assertNotIn(other_bank.id, [j["id"] for j in journals])
        self.assertTrue(st_other.exists())
