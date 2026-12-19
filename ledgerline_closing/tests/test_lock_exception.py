# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged

from .common import D, LedgerlineClosingCommon


@tagged("post_install", "-at_install")
class TestLockException(LedgerlineClosingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.sudo().write({"fiscalyear_lock_date": D(2025, 10, 31), "purchase_lock_date": D(2025, 9, 30)})

    def _exception_form(self, user=None, **values):
        form = Form(self.env(user=user or self.manager)["ledgerline.lock.exception.wizard"])
        for name, value in values.items():
            setattr(form, name, value)
        return form

    def _create(self, **values):
        values = {"lock_date_field": "fiscalyear_lock_date", "lock_date": D(2025, 9, 30),
                  "applies_to": "user", "user_id": self.accountant, "duration": "1h",
                  "reason": "Late vendor bill BILL/2025/0079"} | values
        if values["applies_to"] != "user":
            values.pop("user_id")
        wizard = self._exception_form(**values).save()
        wizard.action_create()
        return self.env["account.lock_exception"].search([], order="id desc", limit=1)

    def test_default_temporary_date_and_summary(self):
        """S-13: default = end of the month before the current lock; live summary."""
        form = self._exception_form(lock_date_field="purchase_lock_date", user_id=self.accountant, duration="1d")
        self.assertEqual(form.company_lock_date, D(2025, 9, 30))
        self.assertEqual(form.lock_date, D(2025, 8, 31))
        self.assertIn("Minh Le can post Purchases entries dated after 08/31/2025 until", form.summary)
        self.assertIn("Global lock date (10/31/2025) still applies", form.warning)

    def test_exception_applies_to_one_user(self):
        """AC-32.1: exception on Global to 30/09 for user X → X may post on 15/10, the others may not."""
        exception = self._create()
        self.assertEqual(exception.state, "active")
        self.assertEqual(exception.reason, "Late vendor bill BILL/2025/0079")
        self.assertEqual(exception.company_lock_date, D(2025, 10, 31))
        company_x = self.company.with_user(self.accountant)
        company_other = self.company.with_user(self.readonly)
        self.assertEqual(company_x.user_fiscalyear_lock_date, D(2025, 9, 30))
        self.assertEqual(company_other.user_fiscalyear_lock_date, D(2025, 10, 31))
        self.assertFalse(company_x._get_violated_lock_dates(D(2025, 10, 15), False, self.journal_misc))
        self.assertTrue(company_other._get_violated_lock_dates(D(2025, 10, 15), False, self.journal_misc))
        self.assertAlmostEqual(
            exception.end_datetime, fields.Datetime.now() + datetime.timedelta(hours=1),
            delta=datetime.timedelta(minutes=5))

    def test_exception_expires(self):
        """AC-32.2: after the end date the exception is Expired and the user is blocked again."""
        exception = self._create()
        exception.sudo().end_datetime = fields.Datetime.now() - datetime.timedelta(minutes=1)
        self.env["res.company"].invalidate_model()
        self.assertEqual(exception.state, "expired")
        self.assertEqual(self.company.with_user(self.accountant).user_fiscalyear_lock_date, D(2025, 10, 31))

    def test_revoke_is_immediate(self):
        """AC-32.3: Revoke from the list or the Lock Dates screen takes effect immediately."""
        exception = self._create(applies_to="everyone", duration="none")
        self.assertFalse(exception.user_id)
        self.assertFalse(exception.end_datetime)
        wizard = self._wizard()
        self.assertIn(exception, wizard.exception_ids)
        self.assertEqual(wizard.line_ids[3].exception_label, "1 active")
        exception.with_user(self.manager).action_revoke()
        self.assertEqual(exception.state, "revoked")
        self.assertEqual(self.company.with_user(self.accountant).user_fiscalyear_lock_date, D(2025, 10, 31))
        self.assertNotIn(exception, self._wizard().exception_ids)

    def test_reason_is_mandatory(self):
        """BR-LK-07: the reason is mandatory in our wizard (optional in Community)."""
        with self.assertRaises(AssertionError):  # required field in the form
            self._exception_form(lock_date_field="fiscalyear_lock_date", user_id=self.accountant).save()
        wizard = self._exception_form(lock_date_field="fiscalyear_lock_date", user_id=self.accountant,
                                      reason="x").save()
        wizard.reason = "   "
        with self.assertRaises(UserError):
            wizard.action_create()

    def test_temporary_date_before_current_lock(self):
        """BR-LK-07: the temporary date must be before the current lock date, which must be set."""
        with self.assertRaises(ValidationError):
            self._exception_form(lock_date_field="fiscalyear_lock_date", lock_date=D(2025, 10, 31),
                                 user_id=self.accountant, reason="x").save()
        with self.assertRaises(ValidationError):
            self._exception_form(lock_date_field="sale_lock_date", lock_date=D(2025, 1, 31),
                                 user_id=self.accountant, reason="x").save()

    def test_until_duration_and_me(self):
        """BR-LK-07 presets: 'Until' needs a future datetime; 'Me' targets the current user."""
        end = fields.Datetime.now() + datetime.timedelta(days=3)
        exception = self._create(applies_to="me", duration="until", end_datetime=end)
        self.assertEqual(exception.user_id, self.manager)
        self.assertEqual(exception.end_datetime, end.replace(microsecond=0))
        wizard = self._exception_form(user_id=self.accountant, duration="until",
                                      end_datetime=fields.Datetime.now() - datetime.timedelta(days=1),
                                      reason="x").save()
        with self.assertRaises(UserError):
            wizard.action_create()

    def test_inbox_notification_to_grantee(self):
        """BR-NT-03: the user who receives the exception gets a message; Community logs the company chatter."""
        self._create()
        self.env.cr.precommit.run()  # Community tracking is written at commit time
        notified = self.env["mail.message"].sudo().search([("partner_ids", "in", self.accountant.partner_id.id)])
        self.assertTrue(notified.filtered(lambda m: "gave you access to entries dated after 09/30/2025" in m.body))
        company_log = self.env["mail.message"].search(
            [("model", "=", "res.company"), ("res_id", "=", self.company.id), ("body", "ilike", "Late vendor bill")])
        self.assertTrue(company_log)

    def test_no_exception_for_hard_lock(self):
        """Community: the hard lock allows no exception; the screen does not offer it."""
        self.company.sudo().hard_lock_date = D(2025, 6, 30)
        wizard = self._wizard()
        hard = wizard.line_ids.filtered("is_hard")
        with self.assertRaises(UserError):
            hard.action_add_exception()
        action = wizard.line_ids[3].action_add_exception()
        self.assertEqual(action["context"]["default_lock_date_field"], "fiscalyear_lock_date")

    def test_exceptions_recreated_when_lock_moves(self):
        """ADR-B3: saving a new lock date keeps Community behaviour (active exceptions recreated)."""
        exception = self._create()
        self._wizard(fiscalyear_lock_date=D(2025, 11, 30)).action_save()
        self.assertEqual(exception.state, "revoked")
        recreated = self.env["account.lock_exception"].search(
            [("state", "in", ["active"]), ("user_id", "=", self.accountant.id)])
        self.assertEqual(recreated.company_lock_date, D(2025, 11, 30))
        self.assertEqual(recreated.reason, exception.reason)
