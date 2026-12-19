# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LedgerlineReconcileCommon


@tagged("post_install", "-at_install")
class TestCandidates(LedgerlineReconcileCommon):
    """BR-BK-02: Community matching domain, ranking, server search, keyset pages of 40."""

    def test_ranking(self):
        by_number = self._invoice(700.0, partner=self.partner_b)
        same_amount_partner = self._invoice(500.0, partner=self.partner_a)
        same_amount = self._invoice(500.0, partner=self.partner_b)
        other = self._invoice(123.0, partner=self.partner_a)
        st_line = self._st_line(500.0, label=f"TT HD {by_number.name}", partner=self.partner_a)
        res = st_line.ledgerline_get_candidates()
        ids = [row["move_id"] for row in res["rows"]]
        self.assertEqual(ids[:3], [by_number.id, same_amount_partner.id, same_amount.id])
        self.assertNotIn(other.id, ids, "default list: reference or amount matches only")
        first = res["rows"][0]
        self.assertEqual(first["reasons"][0], "number_in_label")
        self.assertEqual(res["rows"][1]["reasons"], ["same_amount_partner"])

    def test_partner_filter_and_search(self):
        inv_a = self._invoice(111.0, partner=self.partner_a)
        inv_b = self._invoice(222.0, partner=self.partner_b)
        st_line = self._st_line(50.0)
        rows = st_line.ledgerline_get_candidates(partner_id=self.partner_a.id)["rows"]
        self.assertIn(inv_a.id, [r["move_id"] for r in rows])
        self.assertNotIn(inv_b.id, [r["move_id"] for r in rows])
        rows = st_line.ledgerline_get_candidates(search=inv_b.name)["rows"]
        self.assertEqual([r["move_id"] for r in rows], [inv_b.id])
        rows = st_line.ledgerline_get_candidates(search="222")["rows"]
        self.assertEqual([r["move_id"] for r in rows], [inv_b.id], "search by amount")

    def test_keyset_pages(self):
        invoices = self.env["account.move"]
        for i in range(45):
            invoices |= self._invoice(10.0 + i)
        st_line = self._st_line(1.0)
        page1 = st_line.ledgerline_get_candidates(partner_id=self.partner_a.id, limit=40)
        self.assertEqual(len(page1["rows"]), 40)
        self.assertGreaterEqual(page1["total"], 45)
        page2 = st_line.ledgerline_get_candidates(partner_id=self.partner_a.id, cursor=page1["next_cursor"], limit=40)
        ids1 = {r["id"] for r in page1["rows"]}
        ids2 = {r["id"] for r in page2["rows"]}
        self.assertFalse(ids1 & ids2)
        self.assertTrue(set(self._term_line(invoices).ids) <= ids1 | ids2)

    def test_default_list_without_partner_is_likely_items(self):
        """No partner, no search: only items matching the reference or the amount (index lookups)."""
        same_amount = self._invoice(321.0, partner=self.partner_b)
        by_ref = self._invoice(999.0, partner=self.partner_b)
        other = self._invoice(555.0, partner=self.partner_b)
        st_line = self._st_line(321.0, label=f"Pay {by_ref.name}")
        res = st_line.ledgerline_get_candidates()
        ids = [r["move_id"] for r in res["rows"]]
        self.assertTrue(res["likely_only"])
        self.assertEqual(set(ids), {same_amount.id, by_ref.id})
        self.assertEqual(res["total"], 2)
        self.assertNotIn(other.id, ids)
        self.assertIn(other.id, [r["move_id"] for r in st_line.ledgerline_get_candidates(search="555")["rows"]])

    def test_reconciled_items_excluded(self):
        invoice = self._invoice(300.0)
        st_line = self._st_line(300.0)
        st_line.ledgerline_validate([{"type": "aml", "aml_id": self._term_line(invoice).id}])
        other = self._st_line(300.0)
        self.assertNotIn(invoice.id, [r["move_id"] for r in other.ledgerline_get_candidates()["rows"]])
