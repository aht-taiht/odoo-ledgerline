# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""S-07 Import Statement: Upload (dialog) → Map & check (full page) → Import (BC-6, BR-IM-01..07).

Only the first 20 rows and up to 200 rows with issues are kept in the preview table; the import
reads the file again and creates the transactions in batches of 1,000.
"""
import base64
import binascii
import itertools
import logging
import time
from collections import Counter

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, format_date
from odoo.tools.binary import BinaryBytes

from ..models.ledgerline_import_mapping import DELIMITERS, ENCODINGS
from ..parsers import file_kind, read_table
from ..parsers.sniff import (
    DATE_FORMATS,
    FIELD_LABELS,
    IMPORT_FIELDS,
    MAX_FILE_SIZE,
    MAX_ROWS,
    FileFormat,
    check_required_columns,
    column_samples,
    detect_date_formats,
    detect_format,
    headers_of,
    import_key,
    interpret_rows,
)

_logger = logging.getLogger(__name__)

PREVIEW_ROWS = 20
MAX_ISSUE_ROWS = 200
CREATE_BATCH = 1000


class LedgerlineStatementImport(models.TransientModel):
    _name = "ledgerline.statement.import"
    _description = "Import Bank Statement"

    state = fields.Selection(
        [("upload", "Upload"), ("map", "Map & check"), ("import", "Import")], default="upload", required=True,
    )
    journal_id = fields.Many2one(
        "account.journal", string="Journal", required=True, check_company=True,
        domain="[('type', 'in', ('bank', 'cash', 'credit'))]",
        default=lambda self: self._default_journal(),
    )
    company_id = fields.Many2one(related="journal_id.company_id")
    currency_id = fields.Many2one("res.currency", compute="_compute_currency_id")
    file_data = fields.Binary(string="File", attachment=False)
    file_name = fields.Char()
    file_info = fields.Char(compute="_compute_file_info")
    file_kind = fields.Selection([("csv", "CSV"), ("xlsx", "Excel (XLSX)")])
    encoding = fields.Selection(ENCODINGS)
    delimiter = fields.Selection(DELIMITERS)
    sheet_name = fields.Char(string="Sheet")
    sheet_names = fields.Json()
    header_row = fields.Integer(string="Header row", default=1)
    skip_rows = fields.Integer(string="Rows to skip")
    date_format = fields.Selection(DATE_FORMATS, string="Date format", default="%Y-%m-%d")
    decimal_separator = fields.Char(string="Decimal separator", size=1, default=".")
    thousands_separator = fields.Char(string="Thousands separator", size=1, default=",")
    number_example = fields.Char(compute="_compute_number_example", string="Numbers")
    amount_mode = fields.Selection(
        [("signed", "Single amount column"), ("debit_credit", "Debit and credit columns")],
        string="Amounts", default="signed", required=True,
    )
    invert_sign = fields.Boolean(string="Invert sign", help="Use when the bank shows money out as positive amounts.")
    mapping_id = fields.Many2one(
        "ledgerline.import.mapping", string="Mapping", check_company=True,
        domain="[('company_id', '=', company_id), '|', ('journal_id', '=', False), ('journal_id', '=', journal_id)]",
    )
    mapping_info = fields.Char()
    save_mapping = fields.Boolean(string="Save as template for this journal", default=True)
    mapping_name = fields.Char()
    column_ids = fields.One2many("ledgerline.statement.import.column", "wizard_id", string="Columns")
    line_ids = fields.One2many("ledgerline.statement.import.line", "wizard_id", string="Preview")
    rows_total = fields.Integer(string="Rows read")
    rows_ok = fields.Integer(string="Ready to import")
    rows_error = fields.Integer(string="Errors")
    rows_duplicate = fields.Integer(string="Duplicates skipped")
    rows_skipped = fields.Integer(string="Skipped (zero amount)")
    amount_in = fields.Monetary(string="Money in", currency_field="currency_id")
    amount_out = fields.Monetary(string="Money out", currency_field="currency_id")
    balance_start = fields.Monetary(currency_field="currency_id")
    balance_end = fields.Monetary(currency_field="currency_id")
    period_label = fields.Char()
    balance_ok = fields.Boolean()
    balance_message = fields.Char()
    ambiguous_date = fields.Boolean()
    date_format_confirmed = fields.Boolean()
    blocking_message = fields.Char()
    error_message = fields.Char()
    warning_message = fields.Char()
    skip_invalid = fields.Boolean(string="Skip invalid rows")
    show_issues_only = fields.Boolean(string="Show only rows with issues")
    can_import = fields.Boolean(compute="_compute_can_import")
    import_label = fields.Char(compute="_compute_can_import")

    # ------------------------------------------------------------------
    # Defaults / computes
    # ------------------------------------------------------------------
    def _compute_display_name(self):
        for wizard in self:
            wizard.display_name = self.env._("Import Statement")

    @api.model
    def _default_journal(self):
        journal_id = self.env.context.get("default_journal_id") or self.env.context.get("ledgerline_journal_id")
        if journal_id:
            return self.env["account.journal"].browse(journal_id)
        return self.env["account.journal"].search([
            *self.env["account.journal"]._check_company_domain(self.env.company), ("type", "=", "bank"),
        ], limit=1)

    @api.depends("journal_id")
    def _compute_currency_id(self):
        for wizard in self:
            wizard.currency_id = wizard.journal_id.currency_id or wizard.journal_id.company_id.currency_id \
                or self.env.company.currency_id

    @api.depends("file_name", "file_data", "rows_total")
    def _compute_file_info(self):
        for wizard in self:
            size = len(wizard._ledgerline_raw()) if wizard.file_data else 0
            size_label = f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB"
            wizard.file_info = self.env._("%(size)s · %(rows)s rows", size=size_label, rows=wizard.rows_total) \
                if size else ""

    @api.depends("decimal_separator", "thousands_separator")
    def _compute_number_example(self):
        for wizard in self:
            wizard.number_example = f"1{wizard.thousands_separator or ''}234{wizard.thousands_separator or ''}567" \
                                    f"{wizard.decimal_separator or '.'}89"

    @api.depends("rows_ok", "blocking_message", "rows_error", "skip_invalid", "ambiguous_date", "state")
    def _compute_can_import(self):
        for wizard in self:
            wizard.can_import = (
                wizard.state == "map" and wizard.rows_ok > 0 and not wizard.blocking_message
                and not wizard.ambiguous_date and (not wizard.rows_error or wizard.skip_invalid)
            )
            wizard.import_label = self.env._("Import %(count)s transactions", count=wizard.rows_ok) \
                if wizard.rows_ok != 1 else self.env._("Import 1 transaction")

    # ------------------------------------------------------------------
    # File reading
    # ------------------------------------------------------------------
    def _ledgerline_raw(self):
        self.ensure_one()
        if not self.file_data:
            return b""
        value = self.file_data
        if isinstance(value, str):
            try:
                return base64.b64decode(value)
            except (binascii.Error, ValueError):
                raise UserError(self.env._("The file could not be read. Upload a CSV or Excel (XLSX) file.")) from None
        return bytes(value)

    def _ledgerline_table(self):
        data = self._ledgerline_raw()
        if len(data) > MAX_FILE_SIZE:
            raise UserError(self.env._("This file is larger than 10 MB. Split it by date range and import each part."))
        kind = file_kind(data, self.file_name)
        if kind == "xls":
            raise UserError(self.env._("Old Excel files (.xls) are not supported. Save the file as .xlsx or CSV."))
        if kind not in ("csv", "xlsx"):
            raise UserError(self.env._("The file could not be read. Upload a CSV or Excel (XLSX) file."))
        try:
            table = read_table(data, self.file_name, encoding=self.encoding or None,
                               delimiter=self.delimiter or None, sheet_name=self.sheet_name or None)
        except Exception as error:  # noqa: BLE001 — any parser failure becomes a user message
            raise UserError(self.env._("The file could not be read: %(error)s", error=error)) from None
        if len(table.rows) > MAX_ROWS + 50:
            raise UserError(self.env._("This file has more than 100,000 rows. Split it by date range and import each part."))
        return table

    def _ledgerline_format(self):
        column_map = {}
        for column in self.column_ids:
            if column.field_name and column.field_name not in column_map:
                column_map[column.field_name] = column.name
        return FileFormat(
            header_index=max((self.header_row or 1) - 1, 0),
            skip_rows=self.skip_rows or 0,
            date_format=self.date_format or "%Y-%m-%d",
            decimal_separator=self.decimal_separator or ".",
            thousands_separator=self.thousands_separator if self.thousands_separator is not False else "",
            amount_mode=self.amount_mode,
            invert_sign=self.invert_sign,
            column_map=column_map,
        )

    def _ledgerline_column_commands(self, table, fmt):
        headers, samples = column_samples(table, fmt.header_index)
        field_of = {title: name for name, title in fmt.column_map.items()}
        commands = [Command.clear()]
        for sequence, header in enumerate(headers):
            commands.append(Command.create({
                "sequence": sequence,
                "name": header,
                "sample": " · ".join(samples.get(header, [])),
                "field_name": field_of.get(header, False),
            }))
        return commands

    def _ledgerline_apply_format(self, table, fmt, mapping=None):
        values = {
            "file_kind": table.kind,
            "encoding": table.encoding or False,
            "delimiter": table.delimiter or False,
            "sheet_name": table.sheet_name or False,
            "sheet_names": table.sheet_names or False,
            "header_row": fmt.header_index + 1,
            "skip_rows": fmt.skip_rows,
            "date_format": fmt.date_format,
            "decimal_separator": fmt.decimal_separator,
            "thousands_separator": fmt.thousands_separator,
            "amount_mode": fmt.amount_mode,
            "invert_sign": fmt.invert_sign,
            "column_ids": self._ledgerline_column_commands(table, fmt),
        }
        if mapping:
            values["mapping_id"] = mapping.id
        self.update(values)

    def _ledgerline_mapping_format(self, mapping, table):
        """A saved mapping applies when its columns exist in the file (BR-IM-02, AC-21.3)."""
        fmt = FileFormat(
            header_index=max((mapping.header_row or 1) - 1, 0),
            skip_rows=mapping.skip_rows or 0,
            date_format=mapping.date_format or "%Y-%m-%d",
            decimal_separator=mapping.decimal_separator or ".",
            thousands_separator=mapping.thousands_separator or "",
            amount_mode=mapping.amount_mode,
            invert_sign=mapping.invert_sign,
            column_map=dict(mapping.column_map or {}),
        )
        headers = set(headers_of(table, fmt.header_index))
        if not all(title in headers for title in fmt.column_map.values() if title):
            return None
        return fmt

    def _ledgerline_find_mapping(self, table):
        Mapping = self.env["ledgerline.import.mapping"]
        candidates = self.journal_id.ledgerline_import_mapping_id | Mapping.search([
            ("company_id", "=", self.journal_id.company_id.id), ("file_kind", "=", table.kind),
            "|", ("journal_id", "=", self.journal_id.id), ("journal_id", "=", False),
        ])
        for mapping in candidates:
            if mapping.file_kind != table.kind:
                continue
            fmt = self._ledgerline_mapping_format(mapping, table)
            if fmt:
                return mapping, fmt
        return None, None

    # ------------------------------------------------------------------
    # Checks (BR-IM-03..05)
    # ------------------------------------------------------------------
    def _ledgerline_existing_keys(self, rows):
        """Counter of keys of the journal's transactions in the date range of the file (1 query)."""
        dates = [r.date for r in rows if r.date]
        if not dates:
            return Counter()
        digits = self.currency_id.decimal_places
        result = self.env.execute_query(SQL(
            """SELECT m.date, st.amount, st.payment_ref, m.ref
                 FROM account_bank_statement_line st
                 JOIN account_move m ON m.id = st.move_id
                WHERE st.journal_id = %s AND m.date BETWEEN %s AND %s AND m.state != 'cancel'""",
            self.journal_id.id, min(dates), max(dates),
        ))
        return Counter(import_key(self.journal_id.id, d, a, label, ref, digits) for d, a, label, ref in result)

    def _ledgerline_rows(self, table=None):
        """All rows with their status (ok / error / skipped / duplicate) and the checks summary."""
        table = table or self._ledgerline_table()
        fmt = self._ledgerline_format()
        rows = list(interpret_rows(table, fmt, env_translate=self.env._))
        digits = self.currency_id.decimal_places
        journal_currency = self.currency_id.name
        has_foreign = bool(fmt.column_map.get("amount_currency"))
        summary = {"blocking": False, "currency_rows": 0}
        for row in rows:
            if row.status == "ok" and row.currency and row.currency != journal_currency and not has_foreign:
                summary["currency_rows"] += 1
                summary["blocking"] = self.env._(
                        'The file is in %(cur_file)s but the journal uses %(cur_journal)s. Add an "Amount in currency" '
                        "column or import into a %(cur_file)s journal.",
                        cur_file=row.currency, cur_journal=journal_currency)
        existing = self._ledgerline_existing_keys([r for r in rows if r.status == "ok"])
        for row in rows:
            if row.status != "ok":
                continue
            key = import_key(self.journal_id.id, row.date, row.amount, row.label, row.reference, digits)
            row.key = key
            if existing.get(key):
                existing[key] -= 1
                row.status = "duplicate"
                row.message = self.env._("Duplicate — skipped")
        return rows, summary, fmt

    def _ledgerline_balances(self, rows):
        """BR-IM-06: start/end from the running balance (checked) or from the previous statement."""
        currency = self.currency_id
        valid = [r for r in rows if r.status in ("ok", "duplicate")]
        ready = [r for r in rows if r.status == "ok"]
        total = currency.round(sum(r.amount for r in ready))
        with_balance = [r for r in valid if r.balance is not None]
        if with_balance and len(with_balance) == len(valid):
            file_breaks = None
            for ordered in (valid, list(reversed(valid))):
                breaks = [cur.row_number for prev, cur in itertools.pairwise(ordered)
                          if not currency.is_zero(prev.balance + cur.amount - cur.balance)]
                if file_breaks is None:
                    file_breaks = breaks
                if not breaks:
                    start = currency.round(ordered[0].balance - ordered[0].amount)
                    end = currency.round(ordered[-1].balance)
                    message = False
                    if currency.compare_amounts(start + total, end):
                        message = self.env._(
                            "The ending balance in the file (%(a)s) differs from starting balance + transactions "
                            "(%(b)s). You can import, but the statement will be marked invalid.",
                            a=currency.format(end), b=currency.format(start + total))
                    return start, end, True, False, message
            return (currency.round(valid[0].balance - valid[0].amount), currency.round(valid[-1].balance), False,
                    self.env._("Running balance breaks at row %(row)s", row=file_breaks[0]), False)
        start = self.journal_id.last_statement_id.balance_end_real if self.journal_id.last_statement_id else 0.0
        return start, currency.round(start + total), True, False, False

    def _ledgerline_check(self):
        """Recompute counters, messages and the preview (called on upload and on every change)."""
        for wizard in self:
            if not wizard.file_data:
                continue
            table = wizard._ledgerline_table()
            fmt = wizard._ledgerline_format()
            blocking = False
            missing = check_required_columns(fmt.column_map, fmt.amount_mode)
            labels = FIELD_LABELS(self.env)
            if missing:
                blocking = self.env._("Map a column to %(field)s to continue.", field=labels[missing[0]])
            # Columns: duplicates
            used = {}
            for column in wizard.column_ids.sorted("sequence"):
                status = False
                if column.field_name:
                    if column.field_name in used:
                        status = self.env._("Already used by '%(column)s'", column=used[column.field_name])
                    else:
                        used[column.field_name] = column.name
                if column.status != status:
                    column.status = status
            # Ambiguous dates
            ambiguous = False
            if fmt.column_map.get("date"):
                headers = headers_of(table, fmt.header_index)
                if fmt.column_map["date"] in headers:
                    index = headers.index(fmt.column_map["date"])
                    values = [r[index] for r in table.rows[fmt.header_index + 1:] if index < len(r)]
                    formats, is_ambiguous = detect_date_formats(values)
                    ambiguous = is_ambiguous and fmt.date_format in formats and not wizard.date_format_confirmed
            rows, summary, fmt = ([], {"blocking": False}, fmt) if missing else wizard._ledgerline_rows(table)
            blocking = blocking or summary["blocking"]
            counts = Counter(r.status for r in rows)
            ready = [r for r in rows if r.status == "ok"]
            start, end, balance_ok, balance_message, warning = wizard._ledgerline_balances(rows) if rows else \
                (0.0, 0.0, True, False, False)
            errors = [r for r in rows if r.status == "error"]
            issues = [r for r in rows if r.status != "ok"]
            shown = issues[:MAX_ISSUE_ROWS] if wizard.show_issues_only else rows[:PREVIEW_ROWS] + [
                r for r in issues[:MAX_ISSUE_ROWS] if r not in rows[:PREVIEW_ROWS]]
            dates = [r.date for r in ready]
            ambiguous_message = False
            if ambiguous:
                sample = next((r for r in rows if r.date), None)
                if sample:
                    ambiguous_message = self.env._(
                        "Ambiguous: %(value)s could be %(d1)s or %(d2)s. Choose the format.",
                        value=sample.date.strftime(fmt.date_format),
                        d1=format_date(self.env, sample.date, date_format="MMMM d"),
                        d2=format_date(self.env, sample.date.replace(day=sample.date.month, month=sample.date.day)
                                       if sample.date.day <= 12 else sample.date, date_format="MMMM d"))
            wizard.update({
                "rows_total": len(rows),
                "rows_ok": counts.get("ok", 0),
                "rows_error": counts.get("error", 0),
                "rows_duplicate": counts.get("duplicate", 0),
                "rows_skipped": counts.get("skipped", 0),
                "amount_in": sum(r.amount for r in ready if r.amount > 0),
                "amount_out": sum(r.amount for r in ready if r.amount < 0),
                "balance_start": start,
                "balance_end": end,
                "balance_ok": balance_ok,
                "balance_message": balance_message,
                "period_label": f"{format_date(self.env, min(dates))} → {format_date(self.env, max(dates))}" if dates else "",
                "ambiguous_date": bool(ambiguous_message),
                "blocking_message": blocking or ambiguous_message or False,
                "error_message": errors[0].message if errors else False,
                "warning_message": warning,
                "line_ids": [Command.clear()] + [Command.create({
                    "row_number": r.row_number,
                    "date": r.date,
                    "label": r.label,
                    "partner_name": r.partner_name,
                    "amount": r.amount,
                    "balance": r.balance or 0.0,
                    "has_balance": r.balance is not None,
                    "status": r.status,
                    "message": r.message,
                }) for r in sorted(shown, key=lambda r: r.row_number)],
            })

    @api.onchange("column_ids", "decimal_separator", "thousands_separator", "amount_mode",
                  "invert_sign", "header_row", "skip_rows", "skip_invalid", "show_issues_only", "journal_id")
    def _onchange_ledgerline_check(self):
        if self.state == "map" and self.file_data:
            self._ledgerline_check()

    @api.onchange("date_format")
    def _onchange_ledgerline_date_format(self):
        if self.state == "map" and self.file_data:
            self.date_format_confirmed = True
            self._ledgerline_check()

    def action_confirm_date_format(self):
        """Keep the proposed date format of an ambiguous file."""
        self.ensure_one()
        self.date_format_confirmed = True
        self._ledgerline_check()
        return self._ledgerline_action_map()

    @api.onchange("mapping_id")
    def _onchange_ledgerline_mapping(self):
        if self.state != "map" or not self.file_data or not self.mapping_id:
            return
        table = self._ledgerline_table()
        fmt = self._ledgerline_mapping_format(self.mapping_id, table)
        if not fmt:
            return {"warning": {"title": self.env._("Mapping not applied"), "message": self.env._(
                "The columns of this mapping are not in the file. Map the columns below.")}}
        self._ledgerline_apply_format(table, fmt)
        self.mapping_name = self.mapping_id.name
        self.date_format_confirmed = True
        self._ledgerline_check()
        return None

    @api.onchange("sheet_name", "encoding", "delimiter")
    def _onchange_ledgerline_reread(self):
        if self.state != "map" or not self.file_data:
            return
        table = self._ledgerline_table()
        fmt = detect_format(table)
        self._ledgerline_apply_format(table, fmt)
        self._ledgerline_check()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_upload(self):
        """Upload → Map & check: sniff the file, apply the journal's mapping or guess the columns."""
        self.ensure_one()
        if not self.file_data:
            raise UserError(self.env._("Choose a CSV or Excel file to import."))
        table = self._ledgerline_table()
        if not table.rows:
            raise UserError(self.env._("The file is empty."))
        mapping, fmt = self._ledgerline_find_mapping(table)
        if mapping:
            when = format_date(self.env, mapping.last_used_at.date()) if mapping.last_used_at else ""
            self.mapping_info = self.env._("Applied automatically: last used for this journal on %(date)s", date=when) \
                if when else self.env._("Applied automatically")
            self.mapping_name = mapping.name
        else:
            fmt = detect_format(table)
            self.mapping_name = self.env._("%(journal)s statement (%(kind)s)", journal=self.journal_id.name,
                                           kind=table.kind.upper())
        self._ledgerline_apply_format(table, fmt, mapping=mapping)
        self.date_format_confirmed = bool(mapping)
        self.state = "map"
        self._ledgerline_check()
        return self._ledgerline_action_map()

    def _ledgerline_action_map(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Import Statement"),
            "res_model": self._name,
            "res_id": self.id,
            "views": [(self.env.ref("ledgerline_reconcile.ledgerline_statement_import_view_form_map").id, "form")],
            "target": "current",
        }

    def action_load_another(self):
        self.ensure_one()
        action = self.journal_id.action_ledgerline_import_statement()
        return action

    def action_cancel(self):
        return self.env["ir.actions.actions"]._for_xml_id("account.open_account_journal_dashboard_kanban")

    def action_show_issues(self):
        self.show_issues_only = not self.show_issues_only
        self._ledgerline_check()
        return self._ledgerline_action_map()

    def action_import(self):
        """Create the statement and its transactions (BR-IM-06), then auto-match them (BR-IM-07)."""
        self.ensure_one()
        started = time.monotonic()
        self._ledgerline_check()
        if not self.can_import:
            raise UserError(self.blocking_message or self.error_message or self.env._("Nothing to import."))
        rows, _summary, fmt = self._ledgerline_rows()
        ready = sorted((r for r in rows if r.status == "ok"), key=lambda r: (r.date, r.row_number))
        if not ready:
            raise UserError(self.env._("Nothing to import."))
        journal = self.journal_id
        currencies = {c.name: c for c in self.env["res.currency"].with_context(active_test=False).search(
            [("name", "in", list({r.currency for r in ready if r.currency}))])}
        start, end, _ok, _msg, _warn = self._ledgerline_balances(rows)
        first, last = ready[0].date, ready[-1].date
        name = self.env._("%(journal)s %(start)s – %(end)s", journal=journal.name,
                          start=format_date(self.env, first), end=format_date(self.env, last))
        attachment = self.env["ir.attachment"].create({
            "name": self.file_name or "statement", "raw": BinaryBytes(self._ledgerline_raw()),
            "res_model": "account.bank.statement",
        })
        statement = self.env["account.bank.statement"].create({
            "name": name,
            "journal_id": journal.id,
            "reference": self.file_name,
            "balance_start": start,
            "balance_end_real": end,
            "attachment_ids": [Command.set(attachment.ids)],
        })
        StLine = self.env["account.bank.statement.line"]
        created = StLine
        for index in range(0, len(ready), CREATE_BATCH):
            vals_list = []
            for row in ready[index:index + CREATE_BATCH]:
                vals = {
                    "statement_id": statement.id,
                    "journal_id": journal.id,
                    "date": row.date,
                    "payment_ref": row.label or "/",
                    "amount": row.amount,
                    "partner_name": row.partner_name or False,
                    "account_number": row.account_number or False,
                    "ref": row.reference or False,
                    "transaction_type": row.transaction_type or False,
                    "ledgerline_import_key": row.key,
                }
                if row.notes:
                    vals["narration"] = row.notes
                currency = currencies.get(row.currency)
                if currency and currency != self.currency_id and row.amount_currency:
                    vals.update({"foreign_currency_id": currency.id, "amount_currency": row.amount_currency})
                vals_list.append(vals)
            created |= StLine.create(vals_list)
            self.env.flush_all()
            self.env.invalidate_all()
        self._ledgerline_save_mapping(fmt)
        run = self.env["ledgerline.automatch.run"]._ledgerline_launch(
            "import", journals=journal, st_lines=created, statement=statement)
        _logger.info("Statement import: %s transactions in %.1f s", len(created), time.monotonic() - started)
        message = self.env._("%(count)s transactions imported into %(statement)s. Auto-match is running…",
                             count=len(created), statement=statement.display_name)
        action = journal.action_ledgerline_open_reconcile()
        action["context"] = {**action["context"], "ledgerline_statement_id": statement.id,
                             "ledgerline_notification": message, "ledgerline_run_id": run.id}
        return action

    def _ledgerline_save_mapping(self, fmt):
        if not self.save_mapping:
            return
        values = {
            "name": self.mapping_name or self.env._("%(journal)s statement", journal=self.journal_id.name),
            "journal_id": self.journal_id.id,
            "company_id": self.journal_id.company_id.id,
            "file_kind": self.file_kind or "csv",
            "encoding": self.encoding or False,
            "delimiter": self.delimiter or False,
            "decimal_separator": fmt.decimal_separator,
            "thousands_separator": fmt.thousands_separator,
            "date_format": fmt.date_format,
            "header_row": fmt.header_index + 1,
            "skip_rows": fmt.skip_rows,
            "sheet_name": self.sheet_name or False,
            "amount_mode": fmt.amount_mode,
            "invert_sign": fmt.invert_sign,
            "column_map": fmt.column_map,
            "last_used_at": fields.Datetime.now(),
        }
        mapping = self.mapping_id
        if not mapping:
            mapping = self.env["ledgerline.import.mapping"].search(
                [("name", "=", values["name"]), ("company_id", "=", values["company_id"])], limit=1)
        if mapping:
            mapping.write(values)
        else:
            mapping = self.env["ledgerline.import.mapping"].create(values)
        # sudo: the import remembers its mapping on the journal; the users who import statements (Basic, Full
        # Accounting) cannot edit journals (F-20). Only these two fields are written.
        journal = self.journal_id.sudo()
        if not journal.ledgerline_import_mapping_id:
            journal.ledgerline_import_mapping_id = mapping
        if journal.bank_statements_source == "undefined":
            journal.bank_statements_source = "ledgerline_file_import"


class LedgerlineStatementImportColumn(models.TransientModel):
    _name = "ledgerline.statement.import.column"
    _description = "Import Bank Statement: Column"
    _order = "sequence, id"

    wizard_id = fields.Many2one("ledgerline.statement.import", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer()
    name = fields.Char(string="Column in file", readonly=True)
    sample = fields.Char(string="Sample values", readonly=True)
    field_name = fields.Selection(
        selection="_selection_field_name", string="Import as",
    )
    status = fields.Char()

    @api.model
    def _selection_field_name(self):
        labels = FIELD_LABELS(self.env)
        return [(name, labels[name]) for name in IMPORT_FIELDS]


class LedgerlineStatementImportLine(models.TransientModel):
    _name = "ledgerline.statement.import.line"
    _description = "Import Bank Statement: Preview Row"
    _order = "row_number"

    wizard_id = fields.Many2one("ledgerline.statement.import", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="wizard_id.currency_id")
    row_number = fields.Integer(string="Row")
    date = fields.Date()
    label = fields.Char()
    partner_name = fields.Char(string="Partner")
    amount = fields.Monetary(currency_field="currency_id")
    balance = fields.Monetary(currency_field="currency_id")
    has_balance = fields.Boolean()
    status = fields.Selection(
        [("ok", "Ready"), ("duplicate", "Duplicate — skipped"), ("error", "Error"), ("skipped", "Skipped")],
    )
    message = fields.Char()
