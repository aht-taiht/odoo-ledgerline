# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import M, LedgersCommon


@tagged("post_install", "-at_install")
class TestPairLedgers(LedgersCommon):
    """S03b, S38, S02c, S31: one group per account, one detail row per counterpart pair (amount split)."""

    def opts(self, year=2026):
        return self.year_options(year)

    def moves(self, xmlid, code, year=2026):
        """``(group line, [(date, counterpart, debit, credit)] sorted, rows)`` of the account ``code``."""
        options = self.opts(year)
        line, rows = self.rows(xmlid, options, code)
        payload = self.payload(xmlid, options)
        moves = sorted(
            (self.cell(payload, r, "date"), self.cell(payload, r, "counterpart"),
             self.cell(payload, r, "debit") or 0, self.cell(payload, r, "credit") or 0) for r in rows)
        return line, moves, rows

    # ------------------------------------------------------------------ #
    def test_reports_are_declared(self):
        for xmlid in ("vn_ledger_s03b", "vn_ledger_s38", "vn_ledger_s02c", "vn_ledger_s31"):
            report = self.ledger(xmlid)
            self.assertEqual(report.availability_condition, "coa", xmlid)
            self.assertEqual(report.chart_template, "vn", xmlid)
            self.assertIn(report.ledgerline_handler, self.env, xmlid)

    def test_general_ledger_splits_an_entry_by_counterpart(self):
        """Dr 1311 330 / Cr 511 300 + Cr 33311 30: two rows for 1311, each with its own counterpart and amount."""
        line, moves, _rows = self.moves("vn_ledger_s03b", "1311")
        self.assertEqual(line["group"]["initial"], 150 * M)
        self.assertEqual(moves, [
            ("2026-02-01", "33311", 30 * M, 0),
            ("2026-02-01", "511", 300 * M, 0),
            ("2026-02-15", "112", 0, 80 * M),
            ("2026-03-01", "112", 0, 40 * M),
        ])

    def test_running_balance_runs_from_the_opening_balance(self):
        line, _moves, rows = self.moves("vn_ledger_s03b", "1311")
        payload = self.payload("vn_ledger_s03b", self.opts())
        self.assertEqual([r["rb"] for r in rows], [450 * M, 480 * M, 400 * M, 360 * M])
        index = next(i for i, c in enumerate(payload["columns"]) if c["expression_label"] == "balance")
        self.assertEqual(line["v"][index], 360 * M)

    def test_revenue_account_carries_no_opening_balance(self):
        """511 was closed in 2025: nothing carried into 2026; the row shows the credit side with its counterpart."""
        line, moves, _rows = self.moves("vn_ledger_s03b", "511")
        self.assertEqual(line["group"]["initial"], 0)
        self.assertEqual(moves, [("2026-02-01", "1311", 0, 300 * M)])

    def test_every_group_is_the_sum_of_its_rows(self):
        """The pair rows tie to the journal items: opening + rows = closing balance, for every account."""
        options = self.opts()
        report = self.ledger("vn_ledger_s03b")
        payload = self.payload(report, options)
        index = next(i for i, c in enumerate(payload["columns"]) if c["expression_label"] == "balance")
        checked = 0
        for line in payload["lines"]:
            if line.get("kind") != "account" or not line["group"]["count"]:
                continue
            _line, rows = self.rows("vn_ledger_s03b", options, line["code"])
            net = sum((self.cell(payload, r, "debit") or 0) - (self.cell(payload, r, "credit") or 0) for r in rows)
            self.assertAlmostEqual(line["group"]["initial"] + net, line["v"][index], places=2, msg=line["code"])
            checked += 1
        self.assertGreaterEqual(checked, 10)

    def test_cash_book_is_the_cash_accounts_only(self):
        payload = self.payload("vn_ledger_s02c", self.opts())
        codes = {line["code"] for line in payload["lines"] if line.get("kind") == "account"}
        self.assertEqual(codes, {"111"})
        line, moves, rows = self.moves("vn_ledger_s02c", "111")
        self.assertEqual(moves, [("2026-07-01", "711", 2 * M, 0)])
        self.assertEqual(rows[-1]["rb"], 2 * M)

    def test_bank_book_opening_and_movements(self):
        line, moves, rows = self.moves("vn_ledger_s31", "112")
        self.assertEqual(line["group"]["initial"], 950 * M)
        self.assertEqual(moves, [
            ("2026-02-15", "1311", 80 * M, 0), ("2026-03-01", "1311", 40 * M, 0),
            ("2026-03-20", "3311", 0, 30 * M), ("2026-04-10", "334", 0, 20 * M),
            ("2026-05-01", "635", 0, 5 * M), ("2026-06-01", "211", 0, 60 * M),
        ])
        self.assertEqual(rows[-1]["rb"], 955 * M)

    def test_account_detail_shows_the_partner(self):
        options = self.opts()
        _line, rows = self.rows("vn_ledger_s38", options, "1311")
        payload = self.payload("vn_ledger_s38", options)
        partners = {self.cell(payload, r, "date"): self.cell(payload, r, "partner") for r in rows}
        self.assertEqual(partners["2026-02-15"], "Customer B")
        self.assertEqual(partners["2026-03-01"], "Customer C")

    def test_pages_are_contiguous(self):
        """A page of two rows: the next page starts exactly after the last row of the first, no row twice."""
        options = self.opts()
        report = self.ledger("vn_ledger_s03b")
        line = self.group(self.payload(report, options), "1311")
        comp = report._ledgerline_computation(options)[0]      # the public call keeps pages of 20 rows at least
        page = lambda cursor, direction: comp.handler._ledgerline_page(report, comp, line["id"], cursor, direction, 2)  # noqa: E731
        first = page(line["group"]["cursor_first"], "first")
        self.assertTrue(first["has_next"])
        second = page(first["cursor_next"], "next")
        self.assertFalse(second["has_next"])
        ids = [r["id"] for r in first["rows"] + second["rows"]]
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(set(ids)), 4)
        back = page(second["cursor_prev"], "prev")
        self.assertEqual([r["id"] for r in back["rows"]], [r["id"] for r in first["rows"]])

    def test_entries_without_pairs_are_flagged(self):
        """Journal items posted before the counterpart module have no pairs: the totals are right, the rows are not."""
        self.assertNotIn("counterpart_missing", {w["type"] for w in self.payload("vn_ledger_s03b", self.opts())["warnings"]})
        move = self.entry("2026-10-01", ("112", 7, 0), ("711", 0, 7))
        self.env["l10n_vn_tt99.counterpart.pair"].sudo().search([("move_id", "=", move.id)]).unlink()
        warnings = {w["type"]: w["message"] for w in self.payload("vn_ledger_s03b", self.opts())["warnings"]}
        self.assertIn("counterpart_missing", warnings)
        self.assertIn("2 journal items", warnings["counterpart_missing"])

    def test_the_lines_of_the_pairs_are_indexed(self):
        """Every page joins the pairs on their debit or credit line: without an index each page scans the table."""
        self.env.cr.execute("""
            SELECT i.indexdef FROM pg_indexes i WHERE i.tablename = 'l10n_vn_tt99_counterpart_pair'""")
        definitions = " ".join(row[0] for row in self.env.cr.fetchall())
        for column in ("debit_line_id", "credit_line_id"):
            self.assertIn(f"({column})", definitions, column)
