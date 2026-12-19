# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from freezegun.api import freeze_time

from odoo.addons.l10n_vn_tt99_ledgers.tests.common import LedgersCommon
from odoo.tests import tagged

M = 1_000_000


@tagged("post_install", "-at_install")
class TestStockLedger(LedgersCommon):
    """Inventory ledger by product: opening, receipts, issues and closing, quantity and value, from the valued moves.

    P1 (average cost): 10 @ 100 on 10/12/2025; 10 @ 120 on 01/02/2026 (average 110); out 5 and 3 (550 and 330);
    6 @ 130 on 01/05/2026. P2 (units, received by the dozen): 2 dozens, value 2.400.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.supplier = env.ref("stock.stock_location_suppliers")
        cls.customer = env.ref("stock.stock_location_customers")
        category = env["product.category"].create({"name": "Goods (average cost)", "property_cost_method": "average"})
        cls.p1 = env["product.product"].create({
            "name": "Rice", "default_code": "G01", "is_storable": True, "type": "consu", "categ_id": category.id})
        cls.p2 = env["product.product"].create({
            "name": "Pencil", "default_code": "G02", "is_storable": True, "type": "consu", "categ_id": category.id})
        cls.dozen = env.ref("uom.product_uom_dozen")
        with freeze_time("2025-12-10 08:00:00"):
            cls.move(cls.p1, 10, 100, cls.supplier, cls.stock)
        with freeze_time("2026-02-01 08:00:00"):
            cls.move(cls.p1, 10, 120, cls.supplier, cls.stock)
        with freeze_time("2026-03-01 08:00:00"):
            cls.move(cls.p1, 5, 0, cls.stock, cls.customer)
        with freeze_time("2026-04-01 08:00:00"):
            cls.move(cls.p1, 3, 0, cls.stock, cls.customer)
        with freeze_time("2026-05-01 08:00:00"):
            cls.move(cls.p1, 6, 130, cls.supplier, cls.stock)
        with freeze_time("2026-06-01 08:00:00"):
            cls.p2_move = cls.move(cls.p2, 2, 120, cls.supplier, cls.stock, uom=cls.dozen, value=2400)
            cls.move(cls.p1, 1, 0, cls.stock, cls.stock)          # internal: not valued, not in the ledger
        cls.pending = env["stock.move"].create({
            "product_id": cls.p1.id, "uom_id": cls.p1.uom_id.id, "product_uom_qty": 4,
            "location_id": cls.supplier.id, "location_dest_id": cls.stock.id, "company_id": cls.company.id})
        cls.pending._action_confirm()

    @classmethod
    def move(cls, product, quantity, price, source, destination, uom=None, value=None):
        """A done move; a receipt gets its value as the receipts of Odoo's own tests do (``value_manual`` before done)."""
        vals = {
            "product_id": product.id, "uom_id": (uom or product.uom_id).id, "product_uom_qty": quantity,
            "price_unit": price, "location_id": source.id, "location_dest_id": destination.id,
            "company_id": cls.company.id}
        if source == cls.supplier:
            vals["value_manual"] = value if value is not None else price * quantity
        move = cls.env["stock.move"].create(vals)
        move._action_confirm()
        move._action_assign()
        move.move_line_ids.quantity = quantity
        move.picked = True
        move._action_done()
        return move

    # ------------------------------------------------------------------ #
    @property
    def report(self):
        return self.env.ref("l10n_vn_tt99_stock_ledgers.vn_ledger_stock")

    def options(self, **extra):
        return self.year_options(2026, **extra)

    def index(self, payload):
        return {c["expression_label"]: i for i, c in enumerate(payload["columns"])}

    def figures(self, line, payload):
        i = self.index(payload)
        return {key: line["v"][i[key]] for key in
                ("open_qty", "open_value", "in_qty", "in_value", "out_qty", "out_value", "close_qty", "close_value")}

    def card(self, code):
        options = self.options()
        payload = self.payload(self.report, options)
        line = self.group(payload, code)
        page = self.report.ledgerline_get_page(options, line["id"], line["group"]["cursor_first"], "first", 50)
        return payload, line, page["rows"]

    def test_the_record_rules_of_the_stock_moves_apply(self):
        """Pencil (G02) hidden from readers by a rule on the stock moves: not in the ledger of the accountant."""
        self.hide("stock.move", f"[('product_id', '!=', {self.p2.id})]")
        payload = self.read_as_accountant(self.report, self.options(), "vn_stock_rule")
        codes = [line.get("code") for line in payload["lines"]]
        self.assertIn("g01", codes)
        self.assertNotIn("g02", codes)

    def test_report_is_declared(self):
        self.assertEqual(self.report.availability_condition, "coa")
        self.assertIn(self.report.ledgerline_handler, self.env)

    def test_summary_of_a_product(self):
        """Opening 10 (1.000), receipts 16 (1.980), issues 8 (880), closing 18 (2.100)."""
        payload = self.payload(self.report, self.options())
        line = self.group(payload, "g01")
        self.assertEqual(self.figures(line, payload), {
            "open_qty": 10, "open_value": 1000, "in_qty": 16, "in_value": 1980,
            "out_qty": 8, "out_value": 880, "close_qty": 18, "close_value": 2100})
        self.assertEqual(line["group"]["count"], 4)   # not the internal move, not the move that is not done

    def test_card_runs_quantity_and_value(self):
        payload, _line, rows = self.card("g01")
        i = self.index(payload)
        self.assertEqual([(r["v"][i["date"]], r["v"][i["close_qty"]], r["v"][i["close_value"]]) for r in rows], [
            ("2026-02-01", 20, 2200), ("2026-03-01", 15, 1650), ("2026-04-01", 12, 1320), ("2026-05-01", 18, 2100)])
        self.assertEqual([(r["v"][i["in_qty"]], r["v"][i["in_value"]]) for r in rows][0], (10, 1200))
        self.assertEqual([(r["v"][i["out_qty"]], r["v"][i["out_value"]]) for r in rows][1], (5, 550))

    def test_a_dozen_is_twelve_units(self):
        payload = self.payload(self.report, self.options())
        figures = self.figures(self.group(payload, "g02"), payload)
        self.assertEqual((figures["in_qty"], figures["in_value"], figures["close_qty"]), (24, 2400, 24))

    def test_the_first_period_has_no_opening(self):
        payload = self.payload(self.report, self.year_options(2025))
        self.assertEqual(self.figures(self.group(payload, "g01"), payload), {
            "open_qty": 0, "open_value": 0, "in_qty": 10, "in_value": 1000,
            "out_qty": 0, "out_value": 0, "close_qty": 10, "close_value": 1000})

    def test_total_of_values(self):
        payload = self.payload(self.report, self.options())
        total = next(line for line in payload["lines"] if line.get("kind") == "total")
        i = self.index(payload)
        self.assertEqual(total["v"][i["close_value"]], 2100 + 2400)
        self.assertIsNone(total["v"][i["close_qty"]])      # quantities of different products are not added

    def test_prints_in_the_statutory_layout(self):
        from odoo.addons.ledgerline_reports.engine import export
        self.company.write({"vat": "0312345678"})
        source = export.ExportSource(self.report, self.options(), unfold_all=True)
        xml_id, data = source.handler._ledgerline_pdf_document(source, list(source.iter_rows()))
        # Appendix III of TT99: S11-DN, detailed summary of materials, tools, products and goods
        self.assertEqual(data["form"]["title"], "DETAILED SUMMARY OF MATERIALS, TOOLS, PRODUCTS AND GOODS")
        self.assertEqual(data["form"]["number"], "Form No. S11-DN")
        self.assertTrue(xml_id.endswith("landscape"))
        cells = {cell for row in data["rows"] for cell in row["cells"]}
        self.assertIn("2.100", cells)
        html = self.env["ir.actions.report"]._render_qweb_html(self.env.ref(xml_id), [self.report.id], data=data)[0].decode()
        self.assertIn("DETAILED SUMMARY OF MATERIALS", html)

    def statutory_data(self):
        from odoo.addons.ledgerline_reports.engine import export
        source = export.ExportSource(self.report, self.options(), unfold_all=True)
        return source.handler._ledgerline_pdf_document(source, list(source.iter_rows()))[1]

    def test_the_print_writes_dates_day_first(self):
        """A Vietnamese book reads 01/02/2026, not the ISO 2026-02-01 that wraps in its narrow column."""
        data = self.statutory_data()
        at = next(i for i, column in enumerate(data["columns"]) if column["label"] == "Date")
        dates = [row["cells"][at] for row in data["rows"] if row["cells"][at]]
        self.assertIn("01/02/2026", dates)
        self.assertEqual([d for d in dates if "-" in d], [])

    def test_the_print_keeps_the_voucher_rows_plain(self):
        """The product rows and the total are bold; the vouchers under a product are not."""
        rows = self.statutory_data()["rows"]
        product = next(row for row in rows if row["name"].startswith("[G01]"))
        vouchers = rows[rows.index(product) + 1:rows.index(product) + 5]
        self.assertTrue(product["bold"])
        self.assertTrue(rows[-1]["bold"])
        self.assertEqual([row["bold"] for row in vouchers], [False] * 4, [row["name"] for row in vouchers])

    def test_vietnamese_names(self):
        self.env["res.lang"]._activate_lang("vi_VN")
        self.env["ir.module.module"]._load_module_terms(["l10n_vn_tt99_stock_ledgers"], ["vi_VN"])
        self.assertEqual(self.report.with_context(lang="vi_VN").name, "Sổ nhập xuất tồn theo mặt hàng")
