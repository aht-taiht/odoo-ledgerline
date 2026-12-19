# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LedgerlineCommon


@tagged("post_install", "-at_install")
class TestReportCache(LedgerlineCommon):
    """BR-CA-01..05, NFR-P-14: shared cache validated by the ledger change log."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tb = cls.env.ref("ledgerline_reports.report_trial_balance")
        cls.company.ledgerline_cache_enabled = True

    def setUp(self):
        super().setUp()
        self.env.cr.flush()  # run precommit hooks of the set-up data
        self.env["ledgerline.report.cache"].sudo().search([]).unlink()

    def post_entry(self, amount=123.0):
        move = self.env["account.move"].create({
            "journal_id": self.journal_misc.id,
            "date": "2025-05-05",
            "line_ids": [
                Command.create({"account_id": self.acc_bank.id, "debit": amount}),
                Command.create({"account_id": self.acc_equity.id, "credit": amount}),
            ],
        })
        move.action_post()
        self.env.cr.flush()  # precommit: ledger change row
        return move

    def test_hit_then_invalidated_by_posting(self):
        options = self.year_options(2025)
        first = self.tb.ledgerline_get_report(options)
        self.assertEqual(first["cache_state"], "fresh")
        second = self.tb.ledgerline_get_report(options)
        self.assertEqual(second["cache_state"], "fresh")
        self.assertEqual(second["computed_at"], first["computed_at"])
        self.post_entry()
        third = self.tb.ledgerline_get_report(options)
        self.assertEqual(third["cache_state"], "stale", "posting must invalidate the cached figures")
        refreshed = self.tb.ledgerline_get_report(options, refresh=True)
        bank = self.line_by_id(refreshed, f"H:tb/account_id:{self.acc_bank.id}")
        old_bank = self.line_by_id(first, f"H:tb/account_id:{self.acc_bank.id}")
        index = self.column_index(refreshed, "p0:debit")
        self.assertAlmostEqual(bank["v"][index] - old_bank["v"][index], 123.0, places=2)
        self.assertEqual(self.tb.ledgerline_get_report(options)["cache_state"], "fresh")

    def test_display_options_do_not_change_key_and_draft_is_not_cached(self):
        options = self.year_options(2025)
        self.tb.ledgerline_get_report(options)
        count = self.env["ledgerline.report.cache"].sudo().search_count([])
        self.tb.ledgerline_get_report(dict(options, hide_zero=True, rounding="k"))
        self.assertEqual(self.env["ledgerline.report.cache"].sudo().search_count([]), count)
        payload = self.tb.ledgerline_get_report(dict(options, include_draft=True))
        self.assertEqual(payload["cache_state"], "uncached")

    def test_external_value_and_reconciliation_invalidate(self):
        options = self.year_options(2025)
        self.tb.ledgerline_get_report(options)
        expression = self.env["account.report.expression"].search([], limit=1)
        if expression:
            self.env["account.report.external.value"].create({
                "name": "x", "value": 1, "date": "2025-01-31", "target_report_expression_id": expression.id})
            self.env.cr.flush()
            self.assertEqual(self.tb.ledgerline_get_report(options)["cache_state"], "stale")

    def test_other_permissions_use_other_entries(self):
        """BR-SEC-06: another set of groups never reads this user's entry."""
        options = self.year_options(2025)
        self.tb.ledgerline_get_report(options)
        user = new_test_user(self.env, login="ll_readonly", groups="account.group_account_readonly",
                             company_id=self.company.id, company_ids=[Command.set(self.company.ids)])
        payload = self.tb.with_user(user).ledgerline_get_report(options)
        self.assertEqual(payload["cache_state"], "fresh")
        self.assertEqual(self.env["ledgerline.report.cache"].sudo().search_count([]), 2)

    def test_disabled_cache(self):
        self.company.ledgerline_cache_enabled = False
        payload = self.tb.ledgerline_get_report(self.year_options(2025))
        self.assertEqual(payload["cache_state"], "uncached")

    def test_cleanup_cron(self):
        self.tb.ledgerline_get_report(self.year_options(2025))
        self.env.cr.execute("UPDATE ledgerline_report_cache SET computed_at = computed_at - interval '2 days'")
        self.env["ledgerline.report.cache"]._ledgerline_cron_cleanup()
        self.assertFalse(self.env["ledgerline.report.cache"].sudo().search_count([]))

    # -- the record rules of the reader are part of the key --------------------------------------------------------
    def reader(self, login):
        return new_test_user(self.env, login=login, groups="account.group_account_readonly",
                             company_id=self.company.id, company_ids=[Command.set(self.company.ids)])

    def restrict(self, domain):
        """A read restriction on the journal items (Odoo 20 ``ir.access`` without group = global record rule)."""
        return self.env["ir.access"].create({
            "name": "test: hide the bank account", "model_id": self.env["ir.model"]._get_id("account.move.line"),
            "operation": "r", "domain": domain})

    def bank_ids(self, payload):
        return [line["id"] for line in payload["lines"] if line["id"] == f"H:tb/account_id:{self.acc_bank.id}"]

    def test_a_rule_that_depends_on_the_user_splits_the_cache(self):
        """Same groups, same companies, but a rule hides the bank from the first reader only: the second reader must
        not be served the figures computed for the first one."""
        self.post_entry()
        first, second = self.reader("ll_rule_first"), self.reader("ll_rule_second")
        self.restrict(f"[('account_id', '!=', {self.acc_bank.id})] if user.id == {first.id} else []")
        options = self.year_options(2025)
        self.assertFalse(self.bank_ids(self.tb.with_user(first).ledgerline_get_report(options)))
        self.assertTrue(self.bank_ids(self.tb.with_user(second).ledgerline_get_report(options)))

    def test_a_new_rule_is_not_bypassed_by_the_cache(self):
        """The cached figures of a reader are not served to them once a rule hides part of them."""
        self.post_entry()
        reader = self.reader("ll_rule_later")
        options = self.year_options(2025)
        self.assertTrue(self.bank_ids(self.tb.with_user(reader).ledgerline_get_report(options)))
        self.restrict(f"[('account_id', '!=', {self.acc_bank.id})]")
        self.assertFalse(self.bank_ids(self.tb.with_user(reader).ledgerline_get_report(options)))

    def test_figures_computed_as_superuser_are_not_served_to_a_reader(self):
        """A computation in sudo ignores the rules: its entry is never the entry of a reader with the same groups."""
        self.post_entry()
        reader = self.reader("ll_rule_sudo")
        self.restrict(f"[('account_id', '!=', {self.acc_bank.id})]")
        options = self.year_options(2025)
        self.tb.with_user(reader).sudo().ledgerline_get_report(options)
        self.assertFalse(self.bank_ids(self.tb.with_user(reader).ledgerline_get_report(options)))

    def test_a_rule_on_any_model_is_part_of_the_key(self):
        """Not only the journal items: a rule that depends on the user on another model (taxes) splits the key too."""
        from odoo.addons.ledgerline_reports.engine import cache
        first, second = self.reader("ll_rule_tax_first"), self.reader("ll_rule_tax_second")
        self.assertEqual(cache.permission_fingerprint(self.env(user=first)), cache.permission_fingerprint(self.env(user=second)))
        self.env["ir.access"].create({
            "name": "test: taxes per user", "model_id": self.env["ir.model"]._get_id("account.tax"), "operation": "r",
            "domain": f"[('id', '!=', 0)] if user.id == {first.id} else []"})
        self.assertNotEqual(cache.permission_fingerprint(self.env(user=first)), cache.permission_fingerprint(self.env(user=second)))

    def test_a_custom_rule_through_a_relation_is_not_cached(self):
        """A rule through a relation (journal_id.code) keeps its text when the data behind it changes: such a reader's
        figures are computed every time, never cached."""
        reader = self.reader("ll_rule_relation")
        self.restrict("[('journal_id.code', '!=', 'ZZZ')]")
        payload = self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))
        self.assertEqual(payload["cache_state"], "uncached")
        self.assertFalse(self.env["ledgerline.report.cache"].sudo().search_count([]))

    def test_a_custom_rule_on_a_plain_field_is_still_cached(self):
        reader = self.reader("ll_rule_plain")
        self.restrict(f"[('account_id', '!=', {self.acc_bank.id})]")
        payload = self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))
        self.assertEqual(payload["cache_state"], "fresh")
        self.assertEqual(self.env["ledgerline.report.cache"].sudo().search_count([]), 1)

    def test_a_custom_rule_on_a_relation_the_ledger_log_does_not_follow_is_not_cached(self):
        """matched_debit_ids is not a field whose changes mark the ledger as changed: never cached."""
        reader = self.reader("ll_rule_o2m")
        self.restrict("[('matched_debit_ids', '=', False)]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "uncached")

    def test_a_custom_rule_on_a_field_the_ledger_log_follows_is_cached(self):
        """tax_ids is a many2many, but its changes mark the ledger as changed: the figures are cached."""
        reader = self.reader("ll_rule_taxes")
        self.restrict("[('tax_ids', 'not in', [0])]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "fresh")

    def test_a_custom_rule_on_a_stored_field_the_ledger_log_does_not_follow_is_not_cached(self):
        """The label of a journal item is a stored column, but changing it does not mark the ledger: never cached."""
        reader = self.reader("ll_rule_label")
        self.restrict("[('name', '!=', 'hidden')]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "uncached")

    def test_a_company_rule_on_something_else_than_the_tree_is_not_cached(self):
        """company_id any [name ...] reads the companies, not the tree: never cached."""
        reader = self.reader("ll_rule_company_name")
        self.restrict("[('company_id', 'any', [('name', '!=', 'hidden')])]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "uncached")

    def test_a_rule_through_the_entry_on_a_field_the_log_does_not_follow_is_not_cached(self):
        """A bank transaction rule on the reference of its entry (not a ledger field of the entry): never cached."""
        from odoo.addons.ledgerline_reports.engine import cache
        reader = self.reader("ll_rule_stl_ref")
        self.env["ir.access"].create({
            "name": "test: transactions by entry reference", "operation": "r",
            "model_id": self.env["ir.model"]._get_id("account.bank.statement.line"),
            "domain": "[('move_id', 'any', [('ref', '!=', 'hidden')])]"})
        self.assertIsNone(cache.permission_fingerprint(self.env(user=reader)))

    def test_a_custom_rule_on_a_field_that_is_not_stored_is_not_cached(self):
        """account_code is not a column of the journal item: never cached."""
        reader = self.reader("ll_rule_nonstored")
        self.restrict("[('account_code', '!=', 'ZZZ')]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "uncached")

    def test_the_company_tree_cannot_change(self):
        """The cache trusts rules through the company tree (parent_of / child_of on companies, in Odoo's own rules) only
        because Odoo 20 refuses to change the tree: if that ever changes, the cache must hold the tree in its key."""
        from odoo.exceptions import UserError
        branch = self.env["res.company"].create({"name": "LL tree branch", "parent_id": self.company.id})
        with self.assertRaises(UserError):
            branch.parent_id = False

    def test_a_rule_that_names_a_related_record_is_not_cached(self):
        """journal_id != 'some name' searches journals by name: renaming a journal changes it. Never cached."""
        reader = self.reader("ll_rule_journal_name")
        self.restrict("[('journal_id', '!=', 'Hidden journal')]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "uncached")

    def test_a_rule_that_names_a_company_is_not_cached(self):
        """company_id != 'some name' searches companies by name: never cached."""
        reader = self.reader("ll_rule_company_label")
        self.restrict("[('company_id', '!=', 'Hidden company')]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "uncached")

    def test_a_rule_on_journal_ids_is_cached(self):
        reader = self.reader("ll_rule_journal_ids")
        self.restrict(f"[('journal_id', '!=', {self.journal_misc.id + 100000})]")
        self.assertEqual(self.tb.with_user(reader).ledgerline_get_report(self.year_options(2025))["cache_state"], "fresh")
