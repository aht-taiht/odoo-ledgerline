# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import Command
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestReportViewerTour(HttpCase):
    """UC-01..03, NFR-U-03..08: viewer smoke tour (keyboard unfold, infinite scroll, search)."""

    def test_general_ledger_tour(self):
        company = self.env.company
        if not company.chart_template:
            self.env["account.chart.template"].try_loading("generic_coa", company=company, install_demo=False)
        # The demo data switches the admin's default company to the Ledgerline demo company; the tour
        # must open the company that receives the generated entries.
        admin = self.env.ref("base.user_admin")
        admin.write({"company_ids": [Command.link(company.id)], "company_id": company.id})
        journal = self.env["account.journal"].search([("type", "=", "general"), ("company_id", "=", company.id)], limit=1)
        # Dedicated accounts whose codes sort first, so the first (active) row of the ledger is
        # always the one holding the 200 generated lines, whatever demo data exists.
        receivable = self.env["account.account"].create({
            "code": "0LLTOUR1", "name": "Tour receivable", "account_type": "asset_receivable", "reconcile": True,
        })
        income = self.env["account.account"].create({
            "code": "0LLTOUR2", "name": "Tour income", "account_type": "income",
        })
        today = datetime.date.today()
        start = today.replace(month=1, day=1)
        moves = self.env["account.move"].create([
            {
                "journal_id": journal.id,
                "date": start + datetime.timedelta(days=i % max((today - start).days, 1)),
                "ref": f"LLTOUR{i}",
                "line_ids": [
                    Command.create({"account_id": receivable.id, "debit": 10.0 + i, "name": f"LLTOUR{i}"}),
                    Command.create({"account_id": income.id, "credit": 10.0 + i, "name": f"LLTOUR{i}"}),
                ],
            }
            for i in range(200)
        ])
        moves.action_post()
        self.start_tour("/odoo/ledgerline-general-ledger", "ledgerline_general_ledger_tour", login="admin")

    def test_statements_tours(self):
        """BR-CP-02, S-02, BR-AG-03 in the browser."""
        company = self.env.company
        if not company.chart_template:
            self.env["account.chart.template"].try_loading("generic_coa", company=company, install_demo=False)
        journal = self.env["account.journal"].search([("type", "=", "general"), ("company_id", "=", company.id)], limit=1)
        accounts = self.env["account.account"].search([("company_ids", "in", company.id)])
        receivable = accounts.filtered(lambda a: a.account_type == "asset_receivable")[:1]
        income = accounts.filtered(lambda a: a.account_type == "income")[:1]
        partner = self.env["res.partner"].create({"name": "LL Tour Customer"})
        today = datetime.date.today()
        self.env["account.move"].create([{
            "journal_id": journal.id,
            "date": today - datetime.timedelta(days=days),
            "line_ids": [
                Command.create({"account_id": receivable.id, "debit": 100.0, "partner_id": partner.id}),
                Command.create({"account_id": income.id, "credit": 100.0, "partner_id": partner.id}),
            ],
        } for days in (5, 40, 400)]).action_post()
        self.start_tour("/odoo/ledgerline-balance-sheet?cmp=prev:1", "ledgerline_statements_tour", login="admin")
        self.start_tour("/odoo/ledgerline-aged-receivable", "ledgerline_aged_tour", login="admin")
