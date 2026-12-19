# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo.addons.l10n_vn_tt99_statements.tests.common import M, VnCommon  # noqa: F401


class LedgersCommon(VnCommon):
    """The common ledger of the Vietnamese statements (its entries are posted, so they have counterpart pairs)."""

    def ledger(self, xmlid):
        return self.env.ref(f"l10n_vn_tt99_ledgers.{xmlid}")

    def payload(self, report, options):
        report = report if hasattr(report, "ledgerline_get_report") else self.ledger(report)
        self.company.ledgerline_cache_enabled = False
        return report.ledgerline_get_report(options)

    def hide(self, model, domain):
        """A read restriction for everyone but the superuser (Odoo 20: ``ir.access`` without group = the old global
        record rule): what the reader is not allowed to see."""
        return self.env["ir.access"].create({
            "name": f"test: hide from readers ({model})", "model_id": self.env["ir.model"]._get_id(model),
            "operation": "r", "domain": domain})

    def read_as_accountant(self, report, options, login):
        reader = self.create_user(login, "account.group_account_readonly")
        self.company.ledgerline_cache_enabled = False
        return report.with_user(reader).ledgerline_get_report(options)

    def group(self, payload, code):
        """The group line (account or partner) whose code is ``code``."""
        return next(line for line in payload["lines"] if line.get("code") == code)

    def rows(self, xmlid, options, code, limit=200):
        """``(group line, [detail rows in order])`` of a group, all pages."""
        report = self.ledger(xmlid)
        payload = self.payload(report, options)
        line = self.group(payload, code)
        out, cursor, direction = [], line["group"]["cursor_first"], "first"
        while True:
            page = report.ledgerline_get_page(options, line["id"], cursor, direction, limit)
            out += page["rows"]
            if not page["has_next"]:
                return line, out
            cursor, direction = page["cursor_next"], "next"

    def cell(self, payload, row, label):
        """Value of the column ``label`` in a detail row (the running balance replaces ``balance``)."""
        index = next(i for i, c in enumerate(payload["columns"]) if c["expression_label"] == label)
        return row["rb"] if label == "balance" else row["v"][index]
