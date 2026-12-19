# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from .common import D, LedgerlineReconcileCommon


@tagged("post_install", "-at_install")
class TestReconcileItems(LedgerlineReconcileCommon):
    """BC-7: S-10 Reconcile Items and the S-11 wizard (BR-RC-01..05, BR-LK-06, Q-BA-10)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.accountant.group_ids |= cls.env.ref("account.group_account_manager")

    def _lines(self, *moves):
        return self.env["account.move.line"].concat(*[self._term_line(m) for m in moves])

    def _wizard(self, lines, user=None, **vals):
        wizard = self.env["ledgerline.reconcile.wizard"].with_user(user or self.accountant).create(
            {"move_line_ids": [Command.set(lines.ids)], **vals})
        return wizard

    def test_balanced_items_reconcile_without_wizard(self):
        """UC-28: total 0 on one account → reconciled at once, notification, no dialog."""
        invoice = self._invoice(100.0)
        refund = self._invoice(100.0, move_type="out_refund")
        lines = self._lines(invoice, refund)
        action = lines.with_user(self.accountant).ledgerline_action_reconcile()
        self.assertEqual(action["tag"], "display_notification")
        self.assertTrue(all(lines.mapped("reconciled")))
        self.assertIn(invoice.payment_state, ("paid", "reversed"))

    def test_unbalanced_items_open_wizard_and_partial(self):
        """BR-RC-05: partial leaves the rest open on the larger item."""
        invoice = self._invoice(100.0)
        refund = self._invoice(60.0, move_type="out_refund")
        lines = self._lines(invoice, refund)
        action = lines.with_user(self.accountant).ledgerline_action_reconcile()
        self.assertEqual(action["res_model"], "ledgerline.reconcile.wizard")
        wizard = self.env["ledgerline.reconcile.wizard"].with_user(self.accountant).browse(action["res_id"])
        self.assertEqual(wizard.mode, "write_off")
        self.assertFalse(wizard.is_balanced)
        self.assertEqual(wizard.debit_total, 100.0)
        self.assertEqual(wizard.credit_total, 60.0)
        self.assertEqual(wizard.difference, 40.0)
        wizard.mode = "partial"
        wizard.with_user(self.accountant).action_reconcile()
        self.assertTrue(self._term_line(refund).reconciled)
        self.assertFalse(self._term_line(invoice).reconciled)
        self.assertEqual(self._term_line(invoice).amount_residual, 40.0)

    def test_write_off(self):
        """BR-RC-03: write-off entry on the chosen account, items fully reconciled."""
        invoice = self._invoice(100.0, day=D(2026, 10, 1))
        refund = self._invoice(90.0, move_type="out_refund", day=D(2026, 10, 5))
        lines = self._lines(invoice, refund)
        wizard = self._wizard(lines, mode="write_off", account_id=self.expense.id)
        self.assertEqual(wizard.date, D(2026, 10, 5))
        self.assertEqual(wizard.difference, 10.0)
        wizard.action_reconcile()
        self.assertTrue(all(lines.mapped("reconciled")))
        write_off = lines.matched_debit_ids.debit_move_id.move_id | lines.matched_credit_ids.credit_move_id.move_id
        write_off -= invoice | refund
        self.assertEqual(len(write_off), 1)
        self.assertEqual(write_off.state, "posted")
        self.assertEqual(write_off.journal_id.type, "general")
        self.assertEqual(sum(write_off.line_ids.filtered(lambda l: l.account_id == self.expense).mapped("balance")), 10.0)
        self.assertEqual(sum(write_off.line_ids.filtered(lambda l: l.account_id == self.receivable).mapped("balance")), -10.0)
        self.assertEqual(write_off.line_ids.partner_id, self.partner_a)

    def test_write_off_in_a_foreign_currency_keeps_the_exchange_difference_apart(self):
        """F-21: the write-off is the foreign amount left (5) at the rate of the write-off date; what remains of the
        residual in company currency is an exchange difference, booked by the reconciliation, not hidden in the
        write-off expense."""
        eur = self.setup_other_currency("EUR", rates=[("2026-01-01", 2.0), ("2026-11-01", 4.0)])
        invoice = self._invoice(100.0, day=D(2026, 10, 1), currency=eur)  # 100 EUR = 50 at rate 2
        refund = self._invoice(95.0, move_type="out_refund", day=D(2026, 11, 5), currency=eur)  # 95 EUR = 23.75 at 4
        lines = self._lines(invoice, refund)
        wizard = self._wizard(lines, mode="write_off", account_id=self.expense.id)
        self.assertEqual(wizard.difference, 5.0)
        wizard.action_reconcile()
        self.assertTrue(all(lines.mapped("reconciled")))
        entries = (lines.matched_debit_ids.debit_move_id | lines.matched_credit_ids.credit_move_id).move_id \
            - invoice - refund
        expense = entries.line_ids.filtered(lambda line: line.account_id == self.expense)
        self.assertEqual(expense.currency_id, eur)
        self.assertEqual(expense.amount_currency, 5.0)
        self.assertAlmostEqual(expense.balance, 1.25, places=2)  # 5 EUR at the rate of 2026-11-05, not 26.25
        exchange = entries.filtered(lambda move: move.id == self.env.company.currency_exchange_journal_id.id
                                    or move.journal_id == self.env.company.currency_exchange_journal_id)
        self.assertTrue(exchange, "the difference left is an exchange difference entry")
        self.assertAlmostEqual(sum(exchange.line_ids.mapped("debit")), 25.0, places=2)

    def test_write_off_credit_side_with_tax(self):
        """Difference on the credit side, with a tax: base + tax items, items still reconciled."""
        invoice = self._invoice(80.0)
        refund = self._invoice(100.0, move_type="out_refund")
        lines = self._lines(invoice, refund)
        wizard = self._wizard(lines, mode="write_off", account_id=self.revenue.id,
                              tax_ids=[Command.set(self.company_data["default_tax_sale"].ids)])
        self.assertEqual(wizard.difference, -20.0)
        wizard.action_reconcile()
        self.assertTrue(all(lines.mapped("reconciled")))
        write_off = (lines.matched_debit_ids.debit_move_id.move_id | lines.matched_credit_ids.credit_move_id.move_id) - invoice - refund
        self.assertTrue(write_off.line_ids.filtered("tax_line_id"))
        self.assertAlmostEqual(sum(write_off.line_ids.mapped("balance")), 0.0)

    def test_write_off_blocked_by_lock_date(self):
        """BR-RC-03, BR-LK-06, AC-G-RC-1: write-off dated in a locked period is refused."""
        invoice = self._invoice(100.0, day=D(2026, 10, 1))
        refund = self._invoice(90.0, move_type="out_refund", day=D(2026, 10, 5))
        lines = self._lines(invoice, refund)
        self.company.fiscalyear_lock_date = D(2026, 10, 31)
        wizard = self._wizard(lines, mode="write_off", account_id=self.expense.id)
        self.assertIn("Global", wizard.lock_warning)
        with self.assertRaisesRegex(UserError, "lock date"):
            wizard.action_reconcile()
        self.assertFalse(any(lines.mapped("reconciled")))
        wizard.date = D(2026, 11, 2)
        self.assertFalse(wizard.lock_warning)
        wizard.action_reconcile()
        self.assertTrue(all(lines.mapped("reconciled")))

    def test_write_off_needs_account(self):
        invoice = self._invoice(100.0)
        refund = self._invoice(90.0, move_type="out_refund")
        wizard = self._wizard(self._lines(invoice, refund), mode="write_off")
        with self.assertRaisesRegex(UserError, "account"):
            wizard.action_reconcile()

    def test_different_partners_warning(self):
        """BR-RC-02 / Q-BA-10: warn, but allow."""
        other_partner = self.env["res.partner"].create({"name": "Other customer"})
        invoice = self._invoice(100.0, partner=self.partner_a)
        refund = self._invoice(100.0, partner=other_partner, move_type="out_refund")
        lines = self._lines(invoice, refund)
        wizard = self._wizard(lines)
        self.assertEqual(wizard.partner_warning, "Selected items belong to different partners.")
        wizard.action_reconcile()
        self.assertTrue(all(lines.mapped("reconciled")))

    def test_same_partner_no_warning(self):
        lines = self._lines(self._invoice(100.0), self._invoice(50.0, move_type="out_refund"))
        self.assertFalse(self._wizard(lines).partner_warning)

    def test_transfer_between_accounts(self):
        """BR-RC-04: items on different accounts → transfer to the target account, then reconcile."""
        invoice = self._invoice(100.0)
        bill = self._invoice(100.0, move_type="in_invoice")
        lines = self._lines(invoice, bill)
        action = lines.with_user(self.accountant).ledgerline_action_reconcile()
        wizard = self.env["ledgerline.reconcile.wizard"].with_user(self.accountant).browse(action["res_id"])
        self.assertEqual(wizard.mode, "transfer")
        with self.assertRaisesRegex(UserError, "different accounts"):
            wizard.write({"mode": "partial"})
            wizard.action_reconcile()
        wizard.write({"mode": "transfer", "transfer_account_id": self.receivable.id})
        wizard.action_reconcile()
        self.assertTrue(self._term_line(invoice).reconciled)
        self.assertTrue(self._term_line(bill).reconciled)
        self.assertEqual(invoice.payment_state, "paid")
        self.assertEqual(bill.payment_state, "paid")

    def test_transfer_moves_the_balance_between_receivable_accounts(self):
        """AC-29.2: item on a first receivable account, counterpart on a second -> transfer, both 0."""
        r1 = self.env["account.account"].create({
            "name": "QA Receivable 1", "code": "QA9311", "account_type": "asset_receivable",
            "reconcile": True,
        })
        r2 = self.env["account.account"].create({
            "name": "QA Receivable 2", "code": "QA9312", "account_type": "asset_receivable",
            "reconcile": True,
        })

        def move_on(account, move_type):
            move = self.env["account.move"].create({
                "move_type": move_type,
                "partner_id": self.partner_a.id,
                "invoice_date": D(2026, 10, 1),
                "date": D(2026, 10, 1),
                "invoice_line_ids": [Command.create({"name": "line", "quantity": 1.0, "price_unit": 100.0})],
            })
            move.line_ids.filtered(
                lambda line: line.account_id.account_type == "asset_receivable").write({"account_id": account.id})
            move.action_post()
            return move

        invoice = move_on(r1, "out_invoice")
        refund = move_on(r2, "out_refund")
        lines = self._lines(invoice, refund)
        wizard = self._wizard(lines, mode="transfer", transfer_account_id=r2.id)
        wizard.action_reconcile()
        self.assertTrue(all(lines.mapped("reconciled")))

        def balance(account):
            return round(sum(self.env["account.move.line"].search([
                ("account_id", "=", account.id), ("parent_state", "=", "posted")]).mapped("balance")), 2)

        self.assertAlmostEqual(balance(r1), 0.0, places=2)
        self.assertAlmostEqual(balance(r2), 0.0, places=2)
        self.assertIn(invoice.payment_state, ("paid", "reversed"))
        self.assertIn(refund.payment_state, ("paid", "reversed"))

    def test_unreconcile_restores_open_amounts(self):
        """AC-30.1: Unreconcile from S-10 puts every line back to its open amount."""
        invoice = self._invoice(100.0)
        refund = self._invoice(100.0, move_type="out_refund")
        lines = self._lines(invoice, refund)
        lines.reconcile()
        self.assertTrue(all(lines.mapped("reconciled")))
        invoice_term = self._term_line(invoice)
        refund_term = self._term_line(refund)
        self.assertAlmostEqual(invoice_term.amount_residual, 0.0, places=2)
        lines.remove_move_reconcile()
        self.assertFalse(any(lines.mapped("reconciled")))
        self.assertAlmostEqual(invoice_term.amount_residual, 100.0, places=2)
        self.assertAlmostEqual(refund_term.amount_residual, -100.0, places=2)

    def test_transfer_refuses_partly_reconciled_items(self):
        """F-22: the transfer moves the whole original amount (Community change_account); an invoice already partly
        paid would leave the paid part behind on the source account."""
        r1, r2 = (self.env["account.account"].create({
            "name": f"QA Receivable {code}", "code": code, "account_type": "asset_receivable", "reconcile": True,
        }) for code in ("QA9321", "QA9322"))

        def move_on(account, move_type, amount):
            move = self.env["account.move"].create({
                "move_type": move_type, "partner_id": self.partner_a.id,
                "invoice_date": D(2026, 10, 1), "date": D(2026, 10, 1),
                "invoice_line_ids": [Command.create({"name": "line", "quantity": 1.0, "price_unit": amount})],
            })
            move.line_ids.filtered(
                lambda line: line.account_id.account_type == "asset_receivable").write({"account_id": account.id})
            move.action_post()
            return move

        invoice = move_on(r1, "out_invoice", 100.0)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids).create({"amount": 40.0})._create_payments()
        self.assertTrue(self._term_line(invoice).matched_credit_ids)
        refund = move_on(r2, "out_refund", 60.0)
        wizard = self._wizard(self._lines(invoice, refund), mode="transfer", transfer_account_id=r2.id)
        with self.assertRaisesRegex(UserError, "partly reconciled"):
            wizard.action_reconcile()

    def test_transfer_requires_target(self):
        lines = self._lines(self._invoice(100.0), self._invoice(100.0, move_type="in_invoice"))
        wizard = self._wizard(lines)
        with self.assertRaisesRegex(UserError, "Choose the account"):
            wizard.action_reconcile()

    def test_invalid_selection(self):
        invoice = self._invoice(100.0)
        refund = self._invoice(100.0, move_type="out_refund")
        lines = self._lines(invoice, refund)
        with self.assertRaisesRegex(UserError, "Select the items"):
            self.env["account.move.line"].ledgerline_action_reconcile()
        lines.reconcile()
        with self.assertRaisesRegex(UserError, "already reconciled"):
            lines.ledgerline_action_reconcile()
        revenue_line = invoice.line_ids.filtered(lambda l: l.account_id == self.revenue)
        with self.assertRaisesRegex(UserError, "does not allow reconciliation"):
            revenue_line.ledgerline_action_reconcile()

    def test_open_items_domain(self):
        """BR-RC-01: the S-10 action lists only posted, unreconciled items on reconcilable accounts."""
        action = self.env.ref("ledgerline_reconcile.ledgerline_move_line_reconcile_action")
        invoice = self._invoice(100.0)
        draft = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.partner_a.id, "invoice_date": D(2026, 10, 1),
            "invoice_line_ids": [Command.create({"name": "x", "price_unit": 5.0})],
        })
        items = self.env["account.move.line"].search(eval(action.domain))  # noqa: S307 - own static domain
        self.assertIn(self._term_line(invoice), items)
        self.assertFalse(items & draft.line_ids)
        self.assertFalse(items.filtered(lambda l: l.reconciled or not l.account_id.reconcile))

    def test_views_load(self):
        """The list (header buttons, search) and the wizard form render for an accountant."""
        Line = self.env["account.move.line"].with_user(self.accountant)
        view = Line.get_views([(self.env.ref("ledgerline_reconcile.ledgerline_move_line_view_list_reconcile").id, "list"),
                               (self.env.ref("ledgerline_reconcile.ledgerline_move_line_view_search_reconcile").id, "search")])
        self.assertIn("ledgerline_action_reconcile", view["views"]["list"]["arch"])
        lines = self._lines(self._invoice(100.0), self._invoice(40.0, move_type="out_refund"))
        with Form(self._wizard(lines)) as form:
            self.assertEqual(form.mode, "write_off")
            form.account_id = self.expense
            form.mode = "partial"

    def test_security(self):
        """Reconcile Items needs Full Accounting; Billing/Readonly cannot reach the wizard."""
        lines = self._lines(self._invoice(100.0), self._invoice(40.0, move_type="out_refund"))
        menu = self.env.ref("ledgerline_reconcile.ledgerline_reconcile_menu_reconciliation")

        def visible(user):
            return self.env["ir.ui.menu"].with_user(user)._visible_menu_ids()

        self.assertIn(menu.id, visible(self.accountant))
        self.assertNotIn(menu.id, visible(self.basic))
        self.assertNotIn(menu.id, visible(self.readonly))
        for user in (self.basic, self.readonly, self.invoicing):
            with self.assertRaises(AccessError):
                self._wizard(lines, user=user)

    def test_multi_company(self):
        """Items of two companies cannot be reconciled together; wizards are not shared."""
        data2 = self.setup_other_company(name="Other Co")
        company2 = data2["company"]
        self.accountant.company_ids |= company2
        invoice1 = self._invoice(100.0)
        invoice2 = self.env["account.move"].with_company(company2).create({
            "move_type": "out_refund", "partner_id": self.partner_a.id, "invoice_date": D(2026, 10, 1),
            "journal_id": data2["default_journal_sale"].id,
            "invoice_line_ids": [Command.create({"name": "x", "price_unit": 100.0})],
        })
        invoice2.action_post()
        lines = self._term_line(invoice1) + self._term_line(invoice2)
        with self.assertRaisesRegex(UserError, "single company"):
            lines.with_user(self.accountant).ledgerline_action_reconcile()
        wizard = self._wizard(self._term_line(invoice1))
        colleague = new_test_user(
            self.env, login="ll_rec_colleague", groups="account.group_account_user", company_id=self.company.id)
        found = self.env["ledgerline.reconcile.wizard"].with_user(colleague).search([("id", "=", wizard.id)])
        self.assertFalse(found, "Reconcile wizards are private to their creator")

    def test_wizard_currency_fields_have_distinct_labels(self):
        """Both are shown as "Currency" otherwise: search and export cannot tell them apart."""
        fields_ = self.env["ledgerline.reconcile.wizard"]._fields
        self.assertNotEqual(fields_["currency_id"].string, fields_["company_currency_id"].string)
