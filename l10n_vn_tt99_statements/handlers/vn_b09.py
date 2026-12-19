# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""B09-DN — Notes to the financial statements (the figures of the notes)."""
from odoo import models
from odoo.tools import format_amount

from . import vn_base

# Each note is the detail of lines of B01-DN (balances at the date) or B02-DN (figures of the period): the total of
# the note must equal the sum of these lines. ``{code of the note: (statement, [codes of its lines])}``
TIES = {
    "B09_C1": ("b01", ["B01_110"]),
    "B09_C2": ("b01", ["B01_140"]),
    "B09_C3": ("b01", ["B01_220"]),
    "B09_C4": ("b01", ["B01_240"]),
    "B09_C5": ("b01", ["B01_131", "B01_132", "B01_135", "B01_136", "B01_211", "B01_212", "B01_215", "B01_216"]),
    "B09_C6": ("b01", ["B01_150", "B01_230"]),
    "B09_D1": ("b01", ["B01_311", "B01_312", "B01_315", "B01_316", "B01_320", "B01_321", "B01_322",
                       "B01_331", "B01_332", "B01_334", "B01_338", "B01_339", "B01_343"]),
    "B09_D2": ("b01", ["B01_314", "B01_333"]),
    "B09_D3": ("b01", ["B01_163"]),
    "B09_D4": ("b01", ["B01_400"]),
    "B09_E1": ("b02", ["B02_10"]),
    "B09_E2": ("b02", ["B02_21", "B02_22", "B02_31"]),
    "B09_E3": ("b02", ["B02_11", "B02_23", "B02_25", "B02_26", "B02_32"]),
    "B09_E4": ("b02", ["B02_51", "B02_52"]),
    "B09_E5_1": ("b02", ["B02_50"]),
    "B09_E5": ("b02", ["B02_60"]),
}


class LedgerlineHandlerVnB09(models.AbstractModel):
    _name = "ledgerline.handler.vn.b09"
    _inherit = "ledgerline.handler.vn.base"
    _description = "Vietnam B09-DN Handler"

    def _ledgerline_ignores_comparison(self):
        return True

    # ------------------------------------------------------------------ #
    # Computation: the previous year next to the year (as B02), text rows from the company
    # ------------------------------------------------------------------ #
    def _ledgerline_compute(self, report, comp):
        vn_base.add_previous_year_group(comp)
        result = super()._ledgerline_compute(report, comp)
        result = vn_base.merge_text_columns(result, comp)
        info = next((i for i, column in enumerate(result["columns"]) if column["expression_label"] == "info"), None)
        if info is not None:
            texts = self._vn_company_texts(comp)
            for line in result["lines"]:
                if line.get("code") in texts:
                    line["v"][info] = texts[line["code"]]
        return result

    def _vn_company_texts(self, comp):
        """Text of the rows of the general information and policies: what the company says, not what the code assumes."""
        company = comp.company
        partner = company.partner_id
        year_start, year_end = comp.fiscal_year(comp.column_groups[0]["date_to"])
        return {
            "B09_A1": company.name or "",
            "B09_A2": company.vat or "",
            "B09_A3": ", ".join(filter(None, [partner.street, partner.street2, partner.city, partner.state_id.name])),
            "B09_A4": company.phone or "",
            "B09_A5": company.email or "",
            "B09_B1": company.currency_id.name or "",
            "B09_B2": f"{year_start:%d/%m} - {year_end:%d/%m}",
            "B09_B3": company.ledgerline_vn_policy_method or "",
            "B09_B4": company.ledgerline_vn_policy_inventory or "",
            "B09_B5": company.ledgerline_vn_policy_depreciation or "",
        }

    # ------------------------------------------------------------------ #
    # Control lines (screen only)
    # ------------------------------------------------------------------ #
    def _ledgerline_control_checks(self, report, comp, lines):
        return self._vn_check_policies(comp) + self._vn_check_ties(comp, lines)

    def _vn_check_policies(self, comp):
        company = comp.company
        missing = [company._fields[name].string for name in (
            "ledgerline_vn_policy_method", "ledgerline_vn_policy_inventory", "ledgerline_vn_policy_depreciation")
            if not company[name]]
        if not missing:
            return []
        return [{"type": "policy_missing", "level": "warning", "message": self.env._(
            "Accounting policies not filled in (Settings > Accounting > Ledgerline - Vietnam): %(policies)s.",
            policies=", ".join(missing))}]

    def _vn_check_ties(self, comp, lines):
        """Each note adds up to the lines of B01-DN / B02-DN it details, for the year and for the year before."""
        by_code = {line.get("code"): line for line in lines if line.get("code")}
        columns = comp.compiled["columns"]
        balance = [i for i, column in enumerate(columns) if column["expression_label"] == "balance"]
        if not balance:
            return []
        groups = comp.column_groups
        references = {}
        warnings = []
        for note_code, (kind, targets) in TIES.items():
            line = by_code.get(note_code)
            if not line:
                continue
            for gi, group in enumerate(groups):
                offset = gi * len(columns) + balance[0]
                reference = self._vn_reference(comp, references, kind, group)
                other = sum(reference.get(target, 0.0) for target in targets)
                gap = line["v"][offset] - other
                if not comp.is_zero(gap):
                    warnings.append({"type": "note_tie", "level": "danger", "message": self.env._(
                        "Note \"%(note)s\" (%(amount)s) differs from lines %(lines)s of %(statement)s "
                        "(%(other)s) for %(period)s.",
                        note=line["name"], amount=format_amount(self.env, line["v"][offset], comp.currency),
                        lines=", ".join(t.split("_", 1)[1] for t in targets), statement=kind.upper() + "-DN",
                        other=format_amount(self.env, other, comp.currency), period=group["label"])})
        return warnings

    def _vn_reference(self, comp, cache, kind, group):
        """``{code of the line: figure}`` of B01 at the date of the group, or of B02 for the period of the group."""
        key = (kind, group["key"] if kind == "b01" else "all")
        if key not in cache:
            report = self.env.ref("l10n_vn_tt99_statements.vn_report_b01" if kind == "b01"
                                  else "l10n_vn_tt99_statements.vn_report_b02")
            start = comp.fiscal_year(group["date_to"])[0] if kind == "b01" else comp.column_groups[0]["date_from"]
            date_to = group["date_to"] if kind == "b01" else comp.column_groups[0]["date_to"]
            options = {
                "period": {"preset": "custom", "date_from": start.isoformat(), "date_to": date_to.isoformat()},
                "include_draft": comp.options.include_draft, "company_ids": list(comp.options.company_ids),
            }
            payload = report.ledgerline_get_report(options)
            cols = payload["columns"]
            if kind == "b01":
                index = next(i for i, c in enumerate(cols) if c["expression_label"] == "balance")
                cache[key] = {line["code"]: line["v"][index] for line in payload["lines"] if line.get("code")}
            else:
                for gk in {g["key"] for g in comp.column_groups}:
                    index = next(i for i, c in enumerate(cols)
                                 if c["expression_label"] == "balance" and c["group_key"] == gk)
                    cache[("b02", gk)] = {line["code"]: line["v"][index] for line in payload["lines"] if line.get("code")}
        return cache[key] if kind == "b01" else cache[("b02", group["key"])]

    # ------------------------------------------------------------------ #
    # Statutory print
    # ------------------------------------------------------------------ #
    def _vn_statutory_form(self, source):
        _ = self.env._
        return {
            "title": _("NOTES TO THE FINANCIAL STATEMENTS"),
            "number": _("Form No. B 09 - DN"),
            "legal": _("(Issued under Circular No. 99/2025/TT-BTC dated 27/10/2025 of the Ministry of Finance)"),
            "short_name": "B09-DN",
            "period": "range",
        }

    def _vn_statutory_table(self, source, form):
        return self._vn_two_period_table(source, form)
