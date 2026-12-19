# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Deferred Expense / Deferred Revenue reports (`05` §17.5).

The figures come from the invoice lines carrying deferral dates. For documents
generated on validation the amounts already recognised are read from the
recognition entries; manual and pending documents use the same schedule as the
generation (§17.3), so both paths agree.
"""
from __future__ import annotations

import datetime

from odoo import models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import SQL, format_amount

from odoo.addons.ledgerline_reports.engine import paging

LINE_DISPLAY_TYPES = ("line_section", "line_subsection", "line_note")


class LedgerlineHandlerDeferred(models.AbstractModel):
    _name = "ledgerline.handler.deferred"
    _inherit = "ledgerline.report.handler"
    _description = "Deferred Report Handler"

    _ll_deferred_kind = False
    _ll_deferred_group = False
    _ll_deferred_move_types = ()
    _ll_deferred_sign = 1

    # ------------------------------------------------------------------ #
    # Options / domain
    # ------------------------------------------------------------------ #
    def _ledgerline_search_mode(self):
        return "server"

    def _ledgerline_ignores_comparison(self):
        return True

    def _ledgerline_extra_domain(self, report, comp):
        if not self._ll_deferred_kind:
            return None
        return [
            ("ledgerline_deferral_start_date", "!=", False),
            ("account_id.internal_group", "=", self._ll_deferred_group),
            ("move_id.move_type", "in", list(self._ll_deferred_move_types)),
        ]

    def _ll_columns_spec(self, comp):
        group = comp.column_groups[0]
        _ = self.env._
        spec = [
            ("partner", _("Partner"), "string", True),
            ("start_date", _("Start"), "date", True),
            ("end_date", _("End"), "date", True),
            ("status", _("Status"), "string", True),
            ("total", _("Total"), "monetary", False),
            ("before", _("Before"), "monetary", False),
            ("current", _("Current period"), "monetary", False),
            ("later", _("Later"), "monetary", False),
        ]
        return [
            {
                "key": f"{group['key']}:{key}",
                "label": label,
                "group_key": group["key"],
                "group_label": group["label"],
                "expression_label": key,
                "figure_type": figure,
                "blank_if_zero": figure == "monetary",
                "sortable": figure == "monetary",
                "detail_only": detail_only,
            }
            for key, label, figure, detail_only in spec
        ]

    # ------------------------------------------------------------------ #
    # Source rows
    # ------------------------------------------------------------------ #
    def _ll_source_lines(self, comp):
        domain = (
            Domain("company_id", "in", list(comp.options.company_ids))
            & Domain("parent_state", "=", "posted")
            & Domain("display_type", "not in", LINE_DISPLAY_TYPES)
            & Domain("ledgerline_deferral_start_date", "!=", False)
            & Domain("account_id.internal_group", "=", self._ll_deferred_group)
            & Domain("move_id.move_type", "in", list(self._ll_deferred_move_types))
            & Domain("date", "<=", comp.options.date_to)
        )
        if comp.options.partner_ids:
            domain &= Domain("partner_id", "in", list(comp.options.partner_ids))
        floor = comp.options.date_from - datetime.timedelta(days=366)
        domain &= (
            Domain("ledgerline_deferral_end_date", ">=", floor)
            | Domain("date", ">=", comp.options.date_from)
        )
        return self.env["account.move.line"].search(domain)

    def _ll_recognised(self, comp, source_ids):
        """``{source_line_id: (before, current)}`` from the recognition entries."""
        if not source_ids:
            return {}
        companies = list(comp.options.company_ids)
        # Raw SQL skips the record rules of the reader: count only the recognition items and entries they may read.
        readable_lines = self.env["account.move.line"]._search([
            ("company_id", "in", companies), ("ledgerline_deferral_source_line_id", "in", list(source_ids))]).subselect()
        readable_moves = self.env["account.move"]._search([
            ("company_id", "in", companies), ("ledgerline_deferral_role", "=", "recognition"),
            ("state", "!=", "cancel")]).subselect()
        rows = self.env.execute_query(SQL(
            """SELECT r.ledgerline_deferral_source_line_id,
                      SUM(CASE WHEN r.date < %(df)s THEN r.balance ELSE 0 END),
                      SUM(CASE WHEN r.date >= %(df)s AND r.date <= %(dt)s THEN r.balance ELSE 0 END)
                 FROM account_move_line r
                 JOIN account_move rm ON rm.id = r.move_id
                 JOIN account_move_line s
                      ON s.id = r.ledgerline_deferral_source_line_id AND s.account_id = r.account_id
                WHERE r.ledgerline_deferral_source_line_id = ANY(%(ids)s)
                  AND rm.ledgerline_deferral_role = 'recognition'
                  AND rm.state != 'cancel'
                  AND r.id IN %(lines)s AND rm.id IN %(moves)s
                GROUP BY 1""",
            ids=list(source_ids), df=comp.options.date_from, dt=comp.options.date_to,
            lines=readable_lines, moves=readable_moves,
        ))
        return {source_id: (before or 0.0, current or 0.0) for source_id, before, current in rows}

    def _ll_source_rows(self, comp):
        """All deferral source lines of the period with their four figures."""
        cached = getattr(comp, "_ll_deferred_rows", None)
        if cached is not None:
            return cached
        lines = self._ll_source_lines(comp)
        move_ids = set(lines.move_id.ids)
        accounts = self.env["account.account"].sudo().browse(lines.account_id.ids)  # sudo: names of the lines found
        partners = self.env["res.partner"].with_context(active_test=False).sudo().browse(  # sudo: names of the lines
            lines.partner_id.ids)
        moves = self.env["account.move"].browse(list(move_ids))
        move_state = {move.id: move.ledgerline_deferral_state for move in moves}
        generated_ids = {line.id for line in lines if move_state.get(line.move_id.id) == "generated"}
        recognised = self._ll_recognised(comp, generated_ids)
        account_names = {account.id: account.display_name for account in accounts}
        partner_names = {partner.id: partner.display_name for partner in partners}
        move_names = {move.id: move.name for move in moves}
        rows = []
        for line in lines:
            move = line.move_id
            config = move.company_id._ledgerline_deferral_get_config(self._ll_deferred_kind)
            generated = move.ledgerline_deferral_state == "generated"
            total = line.balance
            if generated:
                before, current = recognised.get(line.id, (0.0, 0.0))
                later = total - before - current
            else:
                schedule = line._ledgerline_deferral_schedule(config)
                if not schedule:
                    continue
                before = sum(amount for date, amount in schedule if date < comp.options.date_from)
                current = sum(amount for date, amount in schedule
                              if comp.options.date_from <= date <= comp.options.date_to)
                later = sum(amount for date, amount in schedule if date > comp.options.date_to)
            sign = self._ll_deferred_sign
            values = [sign * total, sign * before, sign * current, sign * later]
            if all(comp.is_zero(value) for value in values):
                continue
            state = move.ledgerline_deferral_state
            status = ("Generated" if generated else "Pending" if state == "pending"
                      else "Failed" if state == "failed" else "Manual")
            rows.append({
                "id": line.id,
                "move_id": move.id,
                "move_name": move_names.get(move.id) or "",
                "date": line.date,
                "account_id": line.account_id.id,
                "account_name": account_names.get(line.account_id.id, ""),
                "partner_id": line.partner_id.id or False,
                "partner_name": partner_names.get(line.partner_id.id, ""),
                "line_name": line.name or "",
                "start": line.ledgerline_deferral_start_date,
                "end": line.ledgerline_deferral_end_date,
                "status": self.env._(status),
                "generated": generated,
                "total": values[0],
                "before": values[1],
                "current": values[2],
                "later": values[3],
            })
        comp._ll_deferred_rows = rows
        return rows

    @staticmethod
    def _ll_matches(row, needle):
        if not needle:
            return True
        needle = needle.lower()
        haystack = " ".join([
            row["account_name"], row["move_name"], row["partner_name"], row["line_name"],
        ]).lower()
        return needle in haystack

    def _ll_filtered_rows(self, comp):
        return [row for row in self._ll_source_rows(comp) if self._ll_matches(row, comp.options.search)]

    def _ll_documents(self, comp, account_id):
        """Document rows of one account, sorted by the report keyset."""
        documents = {}
        for row in self._ll_filtered_rows(comp):
            if row["account_id"] != account_id:
                continue
            entry = documents.setdefault(row["move_id"], {
                "id": row["move_id"],
                "move_name": row["move_name"],
                "date": row["date"],
                "partner_name": row["partner_name"],
                "start": row["start"],
                "end": row["end"],
                "status": row["status"],
                "values": [0.0, 0.0, 0.0, 0.0],
            })
            entry["start"] = min(entry["start"], row["start"]) if entry["start"] else row["start"]
            entry["end"] = max(entry["end"], row["end"]) if entry["end"] else row["end"]
            entry["values"] = [old + new for old, new in zip(
                entry["values"], [row["total"], row["before"], row["current"], row["later"]], strict=True)]
        return sorted(documents.values(), key=lambda doc: (doc["date"], doc["move_name"] or "", doc["id"]))

    # ------------------------------------------------------------------ #
    # Main computation
    # ------------------------------------------------------------------ #
    def _ledgerline_compute(self, report, comp):
        columns = self._ll_columns_spec(comp)
        rows = self._ll_filtered_rows(comp)
        accounts = {}
        for row in rows:
            entry = accounts.setdefault(row["account_id"], {
                "name": row["account_name"],
                "values": [0.0, 0.0, 0.0, 0.0],
                "documents": set(),
            })
            entry["values"] = [old + new for old, new in zip(
                entry["values"], [row["total"], row["before"], row["current"], row["later"]], strict=True)]
            entry["documents"].add(row["move_id"])
        binding = comp.options.digest()
        lines = []
        account_ids = sorted(accounts, key=lambda account_id: accounts[account_id]["name"])
        for account_id in account_ids:
            entry = accounts[account_id]
            line_id = self._ll_line_id(account_id)
            values = [None, None, None, None, *entry["values"]]
            lines.append({
                "id": line_id,
                "parent": None,
                "name": entry["name"],
                "depth": 1,
                "hl": 1,
                "kind": "account",
                "v": values,
                "fl": {},
                "audit": [False, False, False, False, True, True, True, True],
                "foldable": True,
                "group": {
                    "count": len(entry["documents"]),
                    "initial": None,
                    "cursor_first": paging.encode_cursor(self.env, None, None, line_id, binding),
                    "cursor_last": paging.encode_cursor(self.env, None, None, line_id, binding),
                },
                "actions": self._ledgerline_line_actions(report, comp, {"id": line_id, "account_id": account_id}),
                "res_id": account_id,
            })
        totals = [0.0, 0.0, 0.0, 0.0]
        for entry in accounts.values():
            totals = [old + new for old, new in zip(totals, entry["values"], strict=True)]
        lines.append({
            "id": f"H:def/{self._ll_deferred_kind}/total",
            "parent": None,
            "name": self.env._("Total"),
            "depth": 1,
            "hl": 0,
            "kind": "total",
            "v": [None, None, None, None, *totals],
            "fl": {},
            "audit": [False] * len(columns),
            "foldable": False,
        })
        result = {
            "columns": columns,
            "lines": lines,
            "warnings": self._ll_warnings(comp, self._ll_source_rows(comp)),
        }
        if comp.options.search:
            result["search"] = {
                "needle": comp.options.search,
                "matched_lines": len(rows),
                "matched_groups": len(accounts),
            }
        return result

    # ------------------------------------------------------------------ #
    # Control checks (BR-DF-07)
    # ------------------------------------------------------------------ #
    def _ll_deferral_balance(self, comp, account):
        if not account:
            return 0.0
        companies, date_to = list(comp.options.company_ids), comp.options.date_to
        # Raw SQL skips the record rules of the reader: the control total (shown in a warning) reads only the items
        # and entries they may read.
        readable_lines = self.env["account.move.line"]._search([
            ("account_id", "=", account.id), ("company_id", "in", companies), ("date", "<=", date_to)]).subselect()
        readable_moves = self.env["account.move"]._search([
            ("company_id", "in", companies), ("ledgerline_deferral_role", "in", ["origin", "recognition"]),
            ("state", "!=", "cancel")]).subselect()
        rows = self.env.execute_query(SQL(
            """SELECT COALESCE(SUM(l.balance), 0)
                 FROM account_move_line l
                 JOIN account_move m ON m.id = l.move_id
                WHERE l.account_id = %(account)s
                  AND l.company_id = ANY(%(companies)s)
                  AND l.date <= %(dt)s
                  AND m.ledgerline_deferral_role IN ('origin', 'recognition')
                  AND m.state != 'cancel'
                  AND l.id IN %(lines)s AND m.id IN %(moves)s""",
            account=account.id, companies=companies, dt=date_to, lines=readable_lines, moves=readable_moves,
        ))
        return rows[0][0] if rows else 0.0

    def _ll_warnings(self, comp, rows):
        warnings = []
        config = comp.company._ledgerline_deferral_get_config(self._ll_deferred_kind)
        manual = [row for row in rows if not row["generated"] and not comp.is_zero(row["later"])]
        if manual and config["mode"] == "manual":
            batch = self.env["ledgerline.deferral.batch"].search([
                ("company_id", "=", comp.company.id),
                ("kind", "=", self._ll_deferred_kind),
                ("date", "=", comp.options.date_to),
                ("state", "=", "active"),
            ], limit=1)
            total = sum(row["later"] for row in manual)
            if not batch:
                warnings.append({
                    "type": "manual_missing", "level": "warning",
                    "message": self.env._(
                        "Period-end entry not generated for %(date)s. Use Generate entries to post it.",
                        date=comp.options.date_to),
                })
            elif not comp.currency.is_zero(batch.amount_total - total):
                warnings.append({
                    "type": "manual_stale", "level": "warning",
                    "message": self.env._(
                        "Documents changed since the entry of %(date)s (difference %(amount)s). "
                        "Generate again to replace it.",
                        date=comp.options.date_to,
                        amount=format_amount(self.env, total - batch.amount_total, comp.currency)),
                })
        generated = [row for row in rows if row["generated"]]
        if generated:
            account = config["account_id"]
            expected = sum(row["later"] for row in generated)
            actual = self._ll_deferred_sign * self._ll_deferral_balance(comp, account)
            if account and not comp.currency.is_zero(actual - expected):
                warnings.append({
                    "type": "schedule_mismatch", "level": "warning",
                    "message": self.env._(
                        "Deferral entries differ from the schedule by %(amount)s. "
                        "An entry was probably changed manually.",
                        amount=format_amount(self.env, actual - expected, comp.currency)),
                })
        return warnings

    # ------------------------------------------------------------------ #
    # Detail rows (keyset, documents of an account)
    # ------------------------------------------------------------------ #
    def _ll_line_id(self, account_id):
        return f"H:def/{self._ll_deferred_kind}/account:{account_id}"

    def _ll_account_id(self, line_id):
        prefix = f"H:def/{self._ll_deferred_kind}/account:"
        if not line_id or not line_id.startswith(prefix):
            return None
        try:
            return int(line_id[len(prefix):])
        except ValueError:
            return None

    def _ll_document_row(self, line_id, document):
        return {
            "_k_date": document["date"],
            "_k_name": document["move_name"] or "",
            "_k_id": document["id"],
            "balance": 0.0,
            "id": f"{line_id}/move:{document['id']}",
            "v": [
                document["partner_name"],
                document["start"].isoformat() if document["start"] else None,
                document["end"].isoformat() if document["end"] else None,
                document["status"],
                *document["values"],
            ],
            "m": {
                "move_id": document["id"],
                "move_name": document["move_name"],
                "partner_id": False,
            },
        }

    def _ledgerline_detail_rows(self, report, comp, line_id, key, direction, limit):
        account_id = self._ll_account_id(line_id)
        if account_id is None:
            return None
        documents = self._ll_documents(comp, account_id)
        keys = [(doc["date"], doc["move_name"] or "", doc["id"]) for doc in documents]
        indexed = list(zip(keys, documents, strict=True))
        if direction in ("first", "last"):
            selected = indexed[:limit] if direction == "first" else indexed[-limit:]
            has_more = len(indexed) > limit
        elif direction == "next":
            selected = [item for item in indexed if key is not None and item[0] > key]
            has_more = len(selected) > limit
            selected = selected[:limit]
        else:  # prev
            selected = [item for item in indexed if key is not None and item[0] < key]
            has_more = len(selected) > limit
            selected = selected[-limit:]
        return [self._ll_document_row(line_id, document) for _key, document in selected], has_more

    # ------------------------------------------------------------------ #
    # Audit and row actions
    # ------------------------------------------------------------------ #
    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        account_id = self._ll_account_id(line_id)
        if account_id is None:
            return None
        return (
            Domain("company_id", "in", list(comp.options.company_ids))
            & Domain("account_id", "=", account_id)
            & Domain("ledgerline_deferral_start_date", "!=", False)
            & Domain("date", "<=", comp.options.date_to)
        )

    def _ledgerline_line_actions(self, report, comp, line):
        if not isinstance(line, dict) or "account_id" not in line:
            return []
        return [{"key": "journal_items", "label": self.env._("Journal items")}]

    def _ledgerline_line_action_journal_items(self, report, comp, line_id):
        account_id = self._ll_account_id(line_id)
        if account_id is None:
            return None
        return (
            Domain("company_id", "in", list(comp.options.company_ids))
            & Domain("account_id", "=", account_id)
            & Domain("ledgerline_deferral_start_date", "!=", False)
            & Domain("date", "<=", comp.options.date_to)
        )

    # ------------------------------------------------------------------ #
    # Header button "Generate entries" (F-DF-05, §17.5.5)
    # ------------------------------------------------------------------ #
    def _ledgerline_header_actions(self, report, comp):
        config = comp.company._ledgerline_deferral_get_config(self._ll_deferred_kind)
        if config["mode"] != "manual" or not self.env.user.has_group("account.group_account_manager"):
            return []
        return [{"key": "generate", "label": self.env._("Generate entries"), "primary": True}]

    def _ledgerline_header_action_generate(self, report, comp):
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Only an Accounting Administrator can generate period-end entries."))
        if not any(not row["generated"] and not comp.is_zero(row["later"]) for row in self._ll_source_rows(comp)):
            raise UserError(self.env._("No deferred lines to post for this period."))
        options = comp.options
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Generate period-end entries"),
            "res_model": "ledgerline.deferral.generate.wizard",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                "default_company_id": comp.company.id,
                "default_kind": self._ll_deferred_kind,
                "default_date": options.date_to.isoformat(),
                "default_date_from": options.date_from.isoformat(),
                "default_report_options": {
                    "period": {"date_from": options.date_from.isoformat(), "date_to": options.date_to.isoformat()},
                    "partner_ids": list(options.partner_ids),
                },
            },
        }


class LedgerlineHandlerDeferredExpense(models.AbstractModel):
    _name = "ledgerline.handler.deferred.expense"
    _inherit = "ledgerline.handler.deferred"
    _description = "Deferred Expense Handler"

    _ll_deferred_kind = "expense"
    _ll_deferred_group = "expense"
    _ll_deferred_move_types = ("in_invoice", "in_refund", "in_receipt")
    _ll_deferred_sign = 1


class LedgerlineHandlerDeferredRevenue(models.AbstractModel):
    _name = "ledgerline.handler.deferred.revenue"
    _inherit = "ledgerline.handler.deferred"
    _description = "Deferred Revenue Handler"

    _ll_deferred_kind = "revenue"
    _ll_deferred_group = "income"
    _ll_deferred_move_types = ("out_invoice", "out_refund", "out_receipt")
    _ll_deferred_sign = -1
