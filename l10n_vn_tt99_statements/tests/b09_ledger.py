# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from .common import M, VnCommon


class B09Ledger(VnCommon):
    """B09-DN notes: balances at the report date (not movements), tied to B01-DN / B02-DN.

    On top of the common ledger, every note gets a figure of its own (amounts in millions)::

        2025: cash on hand 30, in transit 5, equivalents 25; stock 151..158 = 11/40/7/8/9/(156)/3/2, provision 6;
              tangible cost 80, depreciation 10, intangible 20 / 4; investment property 50 / 5;
              share premium 15, revaluation 12, investment fund 9, other funds 4, treasury shares 6
        2026: loans 70 (short) + 90 (long), accrued 18, other payables 12, provision 8;
              taxes: VAT 30, special consumption 6 + 2 (long), income tax 11 + 15, PIT 4, other 3; receivable 5;
              selling 14, financial income 8, deductions 10, other expenses 4, income tax 15, deferred 2
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        e, emp = cls.entry, cls.partner_e
        cls.company.write({
            "vat": "0312345678", "phone": "+84 28 3822 0000", "email": "ketoan@example.vn",
        })
        cls.company.partner_id.street = "12 Nguyen Hue"
        # 2025
        e("2025-02-01", ("152", 40, 0), ("41111", 0, 40))
        e("2025-02-02", ("111", 30, 0), ("41111", 0, 30))
        e("2025-02-03", ("113", 5, 0), ("41111", 0, 5))
        e("2025-02-04", ("12811", 25, 0), ("41111", 0, 25))
        e("2025-02-05", ("211", 80, 0), ("41111", 0, 80))
        e("2025-02-06", ("41111", 10, 0), ("2141", 0, 10))
        e("2025-02-07", ("213", 20, 0), ("41111", 0, 20))
        e("2025-02-08", ("41111", 4, 0), ("2143", 0, 4))
        e("2025-02-09", ("217", 50, 0), ("41111", 0, 50))
        e("2025-02-10", ("41111", 5, 0), ("2147", 0, 5))
        e("2025-02-11", ("151", 11, 0), ("153", 7, 0), ("154", 8, 0), ("155", 9, 0), ("157", 3, 0), ("158", 2, 0),
          ("41111", 0, 40))
        e("2025-02-12", ("41111", 6, 0), ("2294", 0, 6))
        e("2025-02-13", ("112", 40, 0), ("4112", 0, 15), ("412", 0, 12), ("414", 0, 9), ("418", 0, 4))
        e("2025-02-14", ("419", 6, 0), ("112", 0, 6))
        # 2026
        e("2026-08-01", ("112", 198, 0), ("34111", 0, 70), ("34112", 0, 90), ("3351", 0, 18), ("3388", 0, 12),
          ("35211", 0, 8))
        e("2026-08-02", ("112", 26, 0), ("33321", 0, 6), ("33351", 0, 4), ("33381", 0, 3), ("33341", 0, 11),
          ("33322", 0, 2))
        e("2026-08-03", ("33391", 5, 0), ("112", 0, 5))
        e("2026-09-01", ("641", 14, 0), ("112", 0, 14))
        e("2026-09-02", ("112", 8, 0), ("515", 0, 8))
        e("2026-09-03", ("521", 10, 0), ("1311", 0, 10, cls.partner_b))
        e("2026-09-04", ("811", 4, 0), ("112", 0, 4))
        e("2026-09-05", ("8211", 15, 0), ("33341", 0, 15))
        e("2026-09-06", ("8212", 2, 0), ("347", 0, 2))
        cls.b09 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b09")
        cls.b01 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b01")
        cls.b02 = cls.env.ref("l10n_vn_tt99_statements.vn_report_b02")
        cls.employee = emp

    def p(self, year=2026):
        return self.payload(self.b09, self.year_options(year))

    def assertRow(self, payload, code, current, previous, msg=None):
        self.assertEqual(self.value(payload, code, "balance", "p0"), current * M, f"{code} current {msg or ''}")
        self.assertEqual(self.value(payload, code, "balance", "p1"), previous * M, f"{code} previous {msg or ''}")
