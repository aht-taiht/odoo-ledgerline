# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import LedgerlineCommon


@tagged("post_install", "-at_install")
class TestReportMultiCompany(LedgerlineCommon):
    """BR-MC-01..03, AC-06.1, AC-G-MC-1: selected companies and their currencies."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gl = cls.env.ref("ledgerline_reports.report_general_ledger")
        cls.company.ledgerline_cache_enabled = False

    def _post_company_entry(self, company_data, amount=4321.0, day="2025-03-03"):
        company = company_data["company"]
        move = self.env["account.move"].with_company(company).create({
            "move_type": "entry",
            "journal_id": company_data["default_journal_misc"].id,
            "date": day,
            "ref": f"LL MC {company.id}",
            "line_ids": [
                Command.create({
                    "account_id": company_data["default_account_expense"].id,
                    "debit": amount,
                    "name": "LL MC debit",
                }),
                Command.create({
                    "account_id": company_data["default_account_revenue"].id,
                    "credit": amount,
                    "name": "LL MC credit",
                }),
            ],
        })
        move.action_post()
        return move

    def _payload(self, companies):
        for company in companies:
            if company not in self.env.user.company_ids:
                self.env.user.write({"company_ids": [Command.link(company.id)]})
        env = self.env(context=dict(self.env.context, allowed_company_ids=[company.id for company in companies]))
        return self.gl.with_env(env).ledgerline_get_report(self.year_options(2025))

    def _total(self, payload):
        # The balance column always sums to zero (debits = credits); use the debit total.
        line = self.line_by_id(payload, "H:gl/total")
        return line["v"][self.column_index(payload, "p0:debit")]

    def test_same_currency_companies_are_added_up(self):
        """AC-06.1: two companies in the same currency are summed, not shown one at a time."""
        other_data = self.setup_other_company(
            name="LL Same Currency", currency_id=self.company.currency_id.id)
        other = other_data["company"]
        self._post_company_entry(other_data)

        own = self._total(self._payload(self.company))
        their = self._total(self._payload(other))
        combined = self._payload(self.company | other)

        self.assertEqual(combined["options"]["company_ids"], sorted([self.company.id, other.id]))
        warnings = combined["report"]["warnings"] + combined["warnings"]
        self.assertFalse([w for w in warnings if w["type"] == "currencies"])
        self.assertAlmostEqual(self._total(combined), own + their, places=2)
        self.assertGreater(their, 0.0, "the entry of the second company must be visible")

    def test_different_currency_companies_warn_and_use_the_current_company(self):
        """BR-MC-02 / AC-G-MC-1: mixed currencies warn and only the current company is computed."""
        eur = self.env.ref("base.EUR")
        other_data = self.setup_other_company(name="LL Euro Company", currency_id=eur.id)
        other = other_data["company"]
        self._post_company_entry(other_data)

        own = self._payload(self.company)
        mixed = self._payload(self.company | other)

        warnings = mixed["report"]["warnings"] + mixed["warnings"]
        warning = next(w for w in warnings if w["type"] == "currencies")
        self.assertIn("different currencies", warning["message"])
        self.assertEqual(mixed["options"]["company_ids"], [self.company.id])
        self.assertAlmostEqual(self._total(mixed), self._total(own), places=2)
