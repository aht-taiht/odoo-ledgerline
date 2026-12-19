# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import SQL

from .common import LedgerlineCommon

D = datetime.date


@tagged("post_install", "-at_install")
class TestGeneralLedger(LedgerlineCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gl = cls.env.ref("ledgerline_reports.report_general_ledger")
        cls.company.ledgerline_cache_enabled = False

    def gl_payload(self, **options):
        return self.gl.ledgerline_get_report(self.year_options(2025, **options))

    def test_account_lines_match_oracle(self):
        """BR-GL-01/02: per account opening balance and period movements equal a hand-written SQL."""
        payload = self.gl_payload()
        debit_idx = self.column_index(payload, "p0:debit")
        credit_idx = self.column_index(payload, "p0:credit")
        balance_idx = self.column_index(payload, "p0:balance")
        for account in self.accounts:
            line = self.line_by_id(payload, f"H:gl/account_id:{account.id}")
            if account.internal_group in ("income", "expense"):
                initial, _c = self.oracle_sum(account, D(2025, 1, 1), D(2024, 12, 31))  # empty: period starts FY
                self.assertEqual(initial, 0)
            else:
                initial, _c = self.oracle_sum(account, None, D(2024, 12, 31))
            period_balance, count = self.oracle_sum(account, D(2025, 1, 1), D(2025, 12, 31))
            period_debit, _c = self.oracle_sum(account, D(2025, 1, 1), D(2025, 12, 31), field="debit")
            period_credit, _c = self.oracle_sum(account, D(2025, 1, 1), D(2025, 12, 31), field="credit")
            self.assertAlmostEqual(line["group"]["initial"], initial, places=2, msg=account.code)
            self.assertEqual(line["group"]["count"], count)
            self.assertAlmostEqual(line["v"][balance_idx], initial + period_balance, places=2)
            self.assertAlmostEqual(line["v"][debit_idx], period_debit + max(initial, 0), places=2)
            self.assertAlmostEqual(line["v"][credit_idx], period_credit + max(-initial, 0), places=2)

    def test_income_opening_within_fiscal_year(self):
        """BR-GL-02: an income account carries [FY start, date_from - 1] only."""
        payload = self.gl.ledgerline_get_report({"period": {"preset": "custom", "date_from": "2025-07-01", "date_to": "2025-09-30"}})
        line = self.line_by_id(payload, f"H:gl/account_id:{self.acc_revenue.id}")
        expected, _c = self.oracle_sum(self.acc_revenue, D(2025, 1, 1), D(2025, 6, 30))
        self.assertAlmostEqual(line["group"]["initial"], expected, places=2)
        bank = self.line_by_id(payload, f"H:gl/account_id:{self.acc_bank.id}")
        expected_bank, _c = self.oracle_sum(self.acc_bank, None, D(2025, 6, 30))
        self.assertAlmostEqual(bank["group"]["initial"], expected_bank, places=2)

    def test_draft_and_journal_filters(self):
        """BR-GL-04, BR-OP-02: draft entries and journal filter apply to opening and period."""
        payload = self.gl_payload(include_draft=True, journal_ids=[self.journal_bank.id])
        self.assertTrue(payload["options"]["include_draft"])
        line = self.line_by_id(payload, f"H:gl/account_id:{self.acc_bank.id}")
        initial, _c = self.oracle_sum(self.acc_bank, None, D(2024, 12, 31), states=("posted", "draft"),
                                      journal_ids=[self.journal_bank.id])
        period, count = self.oracle_sum(self.acc_bank, D(2025, 1, 1), D(2025, 12, 31),
                                        states=("posted", "draft"), journal_ids=[self.journal_bank.id])
        self.assertAlmostEqual(line["group"]["initial"], initial, places=2)
        self.assertEqual(line["group"]["count"], count)

    def test_keyset_pages_cover_every_line_once(self):
        """BR-PG-01..04: next pages are contiguous, no duplicate/missing line, running balance exact, no OFFSET."""
        options = self.year_options(2025)
        payload = self.gl.ledgerline_get_report(options)
        account = max(self.accounts, key=lambda a: self.line_by_id(payload, f"H:gl/account_id:{a.id}")["group"]["count"])
        line = self.line_by_id(payload, f"H:gl/account_id:{account.id}")
        expected = self.oracle_lines(account, D(2025, 1, 1), D(2025, 12, 31))
        self.assertGreater(len(expected), 20)
        seen = []
        running = line["group"]["initial"]
        page = self.gl.ledgerline_get_page(options, line["id"], line["group"]["cursor_first"], "first", 20)
        while True:
            for row in page["rows"]:
                aml_id = row["m"]["aml_id"]
                seen.append(aml_id)
                running += dict(expected)[aml_id]
                self.assertAlmostEqual(row["rb"], running, places=2)
            if not page["has_next"]:
                break
            page = self.gl.ledgerline_get_page(options, line["id"], page["cursor_next"], "next", 20)
            self.assertTrue(page["has_prev"])
        self.assertEqual(seen, [aml_id for aml_id, _b in expected])

    def test_last_and_prev_pages(self):
        """BR-PG-04, UX §5.1.4: Last loads the end with exact running balances; Prev goes back."""
        options = self.year_options(2025)
        payload = self.gl.ledgerline_get_report(options)
        account = self.acc_bank
        line = self.line_by_id(payload, f"H:gl/account_id:{account.id}")
        expected = self.oracle_lines(account, D(2025, 1, 1), D(2025, 12, 31))
        last = self.gl.ledgerline_get_page(options, line["id"], line["group"]["cursor_last"], "last", 20)
        ids = [r["m"]["aml_id"] for r in last["rows"]]
        self.assertEqual(ids, [aml_id for aml_id, _b in expected[-20:]])
        balance_idx = self.column_index(payload, "p0:balance")
        self.assertAlmostEqual(last["rows"][-1]["rb"], line["v"][balance_idx], places=2)
        self.assertEqual(last["has_prev"], len(expected) > 20)
        if last["has_prev"]:
            prev = self.gl.ledgerline_get_page(options, line["id"], last["cursor_prev"], "prev", 20)
            prev_ids = [r["m"]["aml_id"] for r in prev["rows"]]
            self.assertEqual(prev_ids, [aml_id for aml_id, _b in expected[-40:-20]])
            self.assertAlmostEqual(
                prev["rows"][-1]["rb"] + dict(expected)[ids[0]], last["rows"][0]["rb"], places=2)

    def test_forged_or_foreign_cursor_rejected(self):
        """ADR-T05: a tampered cursor or a cursor of other options is refused."""
        options = self.year_options(2025)
        payload = self.gl.ledgerline_get_report(options)
        line = self.line_by_id(payload, f"H:gl/account_id:{self.acc_bank.id}")
        page = self.gl.ledgerline_get_page(options, line["id"], line["group"]["cursor_first"], "first", 20)
        raw, signature = page["cursor_next"].rsplit(".", 1)
        with self.assertRaises(UserError):
            self.gl.ledgerline_get_page(options, line["id"], raw + "x." + signature, "next", 20)
        with self.assertRaises(UserError):
            self.gl.ledgerline_get_page(self.year_options(2024), line["id"], page["cursor_next"], "next", 20)
        other = f"H:gl/account_id:{self.acc_revenue.id}"
        with self.assertRaises(UserError):
            self.gl.ledgerline_get_page(options, other, page["cursor_next"], "next", 20)

    def test_page_limit_is_clamped_and_no_offset(self):
        """BR-PG-01/02: limit clamped to 20..500, SQL never uses OFFSET."""
        options = self.year_options(2025)
        payload = self.gl.ledgerline_get_report(options)
        line = self.line_by_id(payload, f"H:gl/account_id:{self.acc_bank.id}")
        queries = []
        cursor_class = type(self.env.cr)
        original = cursor_class.execute

        def spy(cr, query, params=None, log_exceptions=True):
            queries.append(getattr(query, "code", None) or str(query))
            return original(cr, query, params, log_exceptions)

        with patch.object(cursor_class, "execute", spy):
            page = self.gl.ledgerline_get_page(options, line["id"], line["group"]["cursor_first"], "first", 3)
        self.assertLessEqual(len(page["rows"]), 20)
        self.assertGreaterEqual(min(line["group"]["count"], 20), len(page["rows"]))
        self.assertFalse([q for q in queries if "OFFSET" in q.upper()])

    def test_unfold_all_first_pages_single_query(self):
        """BR-PG-06, ADR-T15: first pages of N groups in one windowed query."""
        options = self.year_options(2025)
        payload = self.gl.ledgerline_get_report(options)
        groups = [{"line_id": l["id"], "cursor": l["group"]["cursor_first"]} for l in payload["lines"] if l.get("group")]
        pages = self.gl.ledgerline_get_group_summaries(options, groups, 20)
        self.assertEqual(set(pages), {g["line_id"] for g in groups})
        for group in groups:
            single = self.gl.ledgerline_get_page(options, group["line_id"], group["cursor"], "first", 20)
            self.assertEqual(
                [(r["id"], round(r["rb"], 2)) for r in pages[group["line_id"]]["rows"]],
                [(r["id"], round(r["rb"], 2)) for r in single["rows"]],
            )

    def test_server_search(self):
        """BR-SR-01/02: search runs on every journal item; group totals are the matching totals."""
        options = self.year_options(2025, search="needle3")
        payload = self.gl.ledgerline_get_report(options)
        self.assertEqual(payload["options"]["search"], "needle3")
        extra = SQL("l.name ILIKE %s", "%needle3%")
        _total, expected_count = self.oracle_sum(None, D(2025, 1, 1), D(2025, 12, 31), extra=extra)
        self.assertEqual(payload["search"]["matched_lines"], expected_count)
        for line in payload["lines"]:
            if line.get("group"):
                self.assertIsNone(line["group"]["initial"])
                page = self.gl.ledgerline_get_page(options, line["id"], line["group"]["cursor_first"], "first", 500)
                for row in page["rows"]:
                    self.assertIn("needle3", row["v"][1])
                    self.assertIsNone(row["rb"])

    def test_search_on_account_code(self):
        """BR-SR-01: account code matches return all lines of the account."""
        payload = self.gl.ledgerline_get_report(self.year_options(2025, search=self.acc_equity.code))
        ids = [l["id"] for l in payload["lines"]]
        self.assertIn(f"H:gl/account_id:{self.acc_equity.id}", ids)

    def test_comparison_ignored(self):
        """BR-OP-03: GL has no comparison filter -> option ignored and reported."""
        payload = self.gl_payload(comparison={"mode": "previous", "count": 2})
        self.assertIn("comparison", payload["ignored_options"])
        self.assertEqual(len(payload["column_groups"]), 1)
