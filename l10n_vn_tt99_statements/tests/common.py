# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

M = 1_000_000  # one million dong


class VnCommon(AccountTestInvoicingCommon):
    """A Vietnamese company (chart ``l10n_vn``) with a small, hand-checkable ledger.

    2025 (closed at 31/12/2025): capital 1.000 M; goods bought 200 M, sold 100 M for 150 M; supplier paid 50 M.
    2026 (not closed): sale 300 M + VAT 30 M, receipts 120 M, goods bought 120 M / sold 180 M, prepayment to
    supplier D 30 M, salaries 20 M, interest 5 M, fixed asset 60 M, other income 2 M. See ``_make_ledger``.
    """

    @classmethod
    @AccountTestInvoicingCommon.setup_country("vn")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"fiscalyear_last_month": "12", "fiscalyear_last_day": 31})
        cls.journal = cls.env["account.journal"].search([("company_id", "=", cls.company.id), ("type", "=", "general")], limit=1)
        cls.partner_a = cls.env["res.partner"].create({"name": "Supplier A"})
        cls.partner_b = cls.env["res.partner"].create({"name": "Customer B"})
        cls.partner_c = cls.env["res.partner"].create({"name": "Customer C"})
        cls.partner_d = cls.env["res.partner"].create({"name": "Supplier D"})
        cls.partner_e = cls.env["res.partner"].create({"name": "Employee E"})
        cls._make_ledger()

    # ------------------------------------------------------------------ #
    @classmethod
    def account(cls, code, company=None):
        company = company or cls.company
        return cls.env["account.account"].with_company(company).search(
            [("code", "=", code), ("company_ids", "in", company.id)], limit=1)

    @classmethod
    def entry(cls, date, *lines, company=None, journal=None):
        """Post an entry; ``lines`` = ``(code, debit, credit[, partner])`` (amounts in millions)."""
        company = company or cls.company
        journal = journal or cls.env["account.journal"].search(
            [("company_id", "=", company.id), ("type", "=", "general")], limit=1)
        values = []
        for line in lines:
            code, debit, credit = line[:3]
            account = cls.account(code, company)
            assert account, f"account {code} not found"
            values.append(Command.create({
                "account_id": account.id, "debit": debit * M, "credit": credit * M,
                "partner_id": line[3].id if len(line) > 3 else False, "name": f"VN {code}",
            }))
        move = cls.env["account.move"].with_company(company).create({
            "move_type": "entry", "journal_id": journal.id, "date": date, "line_ids": values})
        move.action_post()
        return move

    @classmethod
    def _make_ledger(cls):
        e = cls.entry
        a, b, c, d, emp = cls.partner_a, cls.partner_b, cls.partner_c, cls.partner_d, cls.partner_e
        # 2025
        e("2025-01-01", ("112", 1000, 0), ("41111", 0, 1000))
        e("2025-03-10", ("156", 200, 0), ("3311", 0, 200, a))
        e("2025-06-01", ("1311", 150, 0, b), ("511", 0, 150))
        e("2025-06-01", ("632", 100, 0), ("156", 0, 100))
        e("2025-07-01", ("3311", 50, 0, a), ("112", 0, 50))
        # closing entries of 2025 (BR-VN-06)
        cls.closing_2025 = e("2025-12-31", ("511", 150, 0), ("911", 0, 150))
        e("2025-12-31", ("911", 100, 0), ("632", 0, 100))
        e("2025-12-31", ("911", 50, 0), ("4212", 0, 50))
        # 2026
        e("2026-02-01", ("1311", 330, 0, b), ("511", 0, 300), ("33311", 0, 30))
        e("2026-02-01", ("632", 180, 0), ("156", 0, 180))
        e("2026-02-15", ("112", 80, 0), ("1311", 0, 80, b))
        e("2026-03-01", ("112", 40, 0), ("1311", 0, 40, c))
        e("2026-03-15", ("156", 120, 0), ("3311", 0, 120, a))
        e("2026-03-20", ("3311", 30, 0, d), ("112", 0, 30))
        e("2026-04-01", ("642", 20, 0), ("334", 0, 20, emp))
        e("2026-04-10", ("334", 20, 0, emp), ("112", 0, 20))
        e("2026-05-01", ("635", 5, 0), ("112", 0, 5))
        e("2026-06-01", ("211", 60, 0), ("112", 0, 60))
        e("2026-07-01", ("111", 2, 0), ("711", 0, 2))

    # ------------------------------------------------------------------ #
    @classmethod
    def create_user(cls, login, groups, company=None):
        company = company or cls.company
        return new_test_user(cls.env, login=login, groups=groups, company_id=company.id,
                             company_ids=[Command.set(company.ids)])

    @staticmethod
    def year_options(year, **extra):
        return dict({"period": {"preset": "custom", "date_from": f"{year}-01-01", "date_to": f"{year}-12-31"}}, **extra)

    @staticmethod
    def as_of(day, **extra):
        return dict({"period": {"preset": "custom", "date_from": f"{day[:4]}-01-01", "date_to": day}}, **extra)

    def payload(self, report, options):
        report = report if hasattr(report, "ledgerline_get_report") else self.env.ref(f"l10n_vn_tt99_statements.{report}")
        self.company.ledgerline_cache_enabled = False
        return report.ledgerline_get_report(options)

    @staticmethod
    def line(payload, code):
        return next(line for line in payload["lines"] if line.get("code") == code)

    @staticmethod
    def col(payload, label, group=None):
        for index, column in enumerate(payload["columns"]):
            if column["expression_label"] == label and (group is None or column["group_key"] == group):
                return index
        raise KeyError(label)

    def value(self, payload, code, label="balance", group=None):
        return self.line(payload, code)["v"][self.col(payload, label, group)]

    @staticmethod
    def day(text):
        return datetime.date.fromisoformat(text)
