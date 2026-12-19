# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime
import random

from odoo import Command
from odoo.tools import SQL

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class LedgerlineCommon(AccountTestInvoicingCommon):
    """Seeded random ledger + independent SQL oracle (`05` §10.1)."""

    SEED = 20261117

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.fiscalyear_last_month = "12"
        cls.company.fiscalyear_last_day = 31
        Account = cls.env["account.account"]
        cls.acc_receivable = cls.company_data["default_account_receivable"]
        cls.acc_payable = cls.company_data["default_account_payable"]
        cls.acc_revenue = cls.company_data["default_account_revenue"]
        cls.acc_expense = cls.company_data["default_account_expense"]
        cls.acc_bank = cls.company_data["default_journal_bank"].default_account_id
        cls.acc_equity = Account.create({"name": "LL Equity", "code": "LL3100", "account_type": "equity"})
        cls.acc_unaffected = Account.search([
            ("company_ids", "in", cls.company.id), ("account_type", "=", "equity_unaffected")], limit=1)
        cls.accounts = (cls.acc_receivable + cls.acc_payable + cls.acc_revenue + cls.acc_expense
                        + cls.acc_bank + cls.acc_equity)
        cls.journal_misc = cls.company_data["default_journal_misc"]
        cls.journal_bank = cls.company_data["default_journal_bank"]
        cls.partners = cls.env["res.partner"].create([{"name": f"LL Partner {i:02d}"} for i in range(8)])
        cls.ledger = cls._make_ledger()

    @classmethod
    def _make_ledger(cls, count=180):
        """Random balanced entries 2024-01-01 .. 2026-12-31 (seeded, reproducible)."""
        rng = random.Random(cls.SEED)
        start = datetime.date(2024, 1, 1)
        vals = []
        draft_vals = []
        accounts = list(cls.accounts)
        for i in range(count):
            date = start + datetime.timedelta(days=rng.randrange(0, 3 * 365))
            debit_acc, credit_acc = rng.sample(accounts, 2)
            amount = round(rng.uniform(1, 5000), 2)
            partner = rng.choice(cls.partners)
            move = {
                "move_type": "entry",
                "journal_id": (cls.journal_misc if i % 3 else cls.journal_bank).id,
                "date": date,
                "ref": f"LLREF{i:04d}",
                "line_ids": [
                    Command.create({"account_id": debit_acc.id, "debit": amount, "partner_id": partner.id,
                                    "name": f"LL line {i} needle{i % 17}"}),
                    Command.create({"account_id": credit_acc.id, "credit": amount, "partner_id": partner.id,
                                    "name": f"LL line {i} counter"}),
                ],
            }
            (draft_vals if i % 10 == 9 else vals).append(move)
        moves = cls.env["account.move"].create(vals)
        moves.action_post()
        drafts = cls.env["account.move"].create(draft_vals)
        return moves | drafts

    # ------------------------------------------------------------------ #
    # Oracle: plain SQL written independently from the engine
    # ------------------------------------------------------------------ #
    def oracle_sum(self, account=None, date_from=None, date_to=None, states=("posted",), field="balance",
                   journal_ids=None, extra=None):
        conditions = [
            SQL("l.company_id = %s", self.company.id),
            SQL("l.parent_state IN %s", tuple(states)),
            SQL("(l.display_type IS NULL OR l.display_type NOT IN ('line_section', 'line_subsection', 'line_note'))"),
        ]
        if account is not None:
            conditions.append(SQL("l.account_id IN %s", tuple(account.ids)))
        if date_from:
            conditions.append(SQL("l.date >= %s", date_from))
        if date_to:
            conditions.append(SQL("l.date <= %s", date_to))
        if journal_ids:
            conditions.append(SQL("l.journal_id IN %s", tuple(journal_ids)))
        if extra is not None:
            conditions.append(extra)
        self.env.flush_all()
        self.env.cr.execute(SQL(
            "SELECT COALESCE(SUM(l.%s), 0), COUNT(*) FROM account_move_line l WHERE %s",
            SQL.identifier(field), SQL(" AND ").join(conditions),
        ))
        total, count = self.env.cr.fetchone()
        return total, count

    def oracle_lines(self, account, date_from, date_to, states=("posted",)):
        self.env.flush_all()
        self.env.cr.execute(SQL(
            """SELECT l.id, l.balance FROM account_move_line l
                WHERE l.company_id = %s AND l.parent_state IN %s AND l.account_id = %s
                  AND l.date BETWEEN %s AND %s
                ORDER BY l.date, COALESCE(l.move_name, ''), l.id""",
            self.company.id, tuple(states), account.id, date_from, date_to,
        ))
        return self.env.cr.fetchall()

    # ------------------------------------------------------------------ #
    @staticmethod
    def year_options(year, **extra):
        return dict({"period": {"preset": "custom", "date_from": f"{year}-01-01", "date_to": f"{year}-12-31"}}, **extra)

    @staticmethod
    def line_by_id(payload, line_id):
        return next(line for line in payload["lines"] if line["id"] == line_id)

    @staticmethod
    def column_index(payload, key):
        return next(i for i, col in enumerate(payload["columns"]) if col["key"] == key)
