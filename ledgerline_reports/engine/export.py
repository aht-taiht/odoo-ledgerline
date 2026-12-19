# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""File exports (BR-EX-01..08, `05` §3.2, ADR-T09).

The file is built from the same computation as the screen (ADR-B5): the report
lines, then — for every unfolded group — the journal items read by keyset
batches of 10,000 rows. XLSX is written with ``constant_memory`` (rows go
straight to disk), CSV row by row: memory does not grow with the number of rows.
"""
from __future__ import annotations

import csv
import json
import os
import tempfile

from . import paging

NUMERIC = ("monetary", "integer", "float", "percentage")
SCALES = {"u": 1, "k": 1000, "m": 1_000_000}


class ExportCancelled(Exception):
    pass


class ExportSuspended(Exception):
    """The time budget of the cron run is spent: resume from the checkpoint."""


class ExportSource:
    """Rows of a report for given options (screen options + unfolded lines)."""

    def __init__(self, report, raw_options, *, unfolded=(), unfold_all=False, hide_zero=False, rounding="u"):
        self.report = report
        self.env = report.env
        self.raw_options = raw_options or {}
        self.comp, self.ignored, self.meta = report._ledgerline_computation(self.raw_options)
        self.handler = self.comp.handler
        self.result = self.handler._ledgerline_compute(self.comp.report, self.comp)
        self.columns = self.result["columns"]
        self.lines = self.result["lines"]
        self.unfold_all = unfold_all
        self.unfolded = set(unfolded or ())
        self.hide_zero = hide_zero
        self.rounding = rounding if rounding in SCALES else "u"
        self.balance_index = next(
            (i for i, c in enumerate(self.columns) if c["expression_label"] == "balance"), None)

    # -------------------------------------------------------------- #
    def _is_unfolded(self, line):
        if not line.get("foldable"):
            return True
        return self.unfold_all or line["id"] in self.unfolded

    def _is_zero(self, line):
        return line.get("kind") != "total" and all(
            not isinstance(v, (int, float)) or abs(v) < 1e-9 for v in line["v"])

    def visible_lines(self):
        hidden_parents = set()
        for line in self.lines:
            parent = line.get("parent")
            if parent in hidden_parents:
                hidden_parents.add(line["id"])
                continue
            if self.hide_zero and self._is_zero(line):
                hidden_parents.add(line["id"])
                continue
            yield line
            if not self._is_unfolded(line):
                hidden_parents.add(line["id"])

    def estimate(self):
        """Rows of the file: visible lines + journal items of unfolded groups (BR-EX-01)."""
        total = 0
        for line in self.visible_lines():
            total += 1
            group = line.get("group")
            if group and group.get("count") and self._is_unfolded(line):
                total += group["count"] + (1 if group.get("initial") is not None else 0)
        return total

    @staticmethod
    def _group_info(line):
        return {"code": line.get("code") or "", "name": line.get("name") or "", "hl": line.get("hl")}

    def iter_rows(self, *, batch=None, on_batch=None, resume=None, on_checkpoint=None):
        """Yield ``{"kind", "depth", "name", "values", "group"}`` in display order.

        ``on_batch(count)`` is called after every batch of detail rows (progress,
        cancellation at batch boundaries — raise :class:`ExportCancelled`).
        ``on_checkpoint(position)`` is called at the same moments with the point
        to resume from (``{"line": index, "cursor": signed cursor or None}``);
        ``resume`` restarts a previous run from such a point (`05` §3.2).
        """
        batch = batch or paging.EXPORT_BATCH
        resume = resume or {}
        resume_line = resume.get("line", 0)
        resume_cursor = resume.get("cursor")
        for position, line in enumerate(self.visible_lines()):
            if position < resume_line:
                continue
            continuing = position == resume_line and bool(resume_cursor)
            info = self._group_info(line)
            if not continuing:
                yield {"kind": line.get("kind") or "line", "depth": line.get("depth") or 1, "name": line["name"],
                       "values": line["v"], "group": info, "ft": line.get("ft") or {}}
            group = line.get("group")
            if not (group and group.get("count") and self._is_unfolded(line)):
                continue
            depth = (line.get("depth") or 1) + 1
            if group.get("initial") is not None and not continuing:
                values = [None] * len(self.columns)
                initial = group["initial"]
                for index, column in enumerate(self.columns):
                    label = column["expression_label"]
                    if label == "debit":
                        values[index] = initial if initial > 0 else None
                    elif label == "credit":
                        values[index] = -initial if initial < 0 else None
                    elif label == "balance":
                        values[index] = initial
                yield {"kind": "initial", "depth": depth, "name": self.env._("Initial balance"),
                       "values": values, "group": info}
            cursor, direction = (resume_cursor, "next") if continuing else (group.get("cursor_first"), "first")
            report = self.comp.report
            while True:
                page = self.handler._ledgerline_page(report, self.comp, line["id"], cursor, direction, batch)
                for row in page["rows"]:
                    values = list(row["v"])
                    if self.balance_index is not None and row.get("rb") is not None:
                        values[self.balance_index] = row["rb"]
                    yield {"kind": "detail", "depth": depth, "name": (row.get("m") or {}).get("move_name") or "",
                           "values": values, "group": info}
                more = page["has_next"] and page["cursor_next"]
                if on_checkpoint:
                    on_checkpoint({"line": position, "cursor": page["cursor_next"]} if more
                                  else {"line": position + 1, "cursor": None})
                if on_batch:
                    on_batch(len(page["rows"]))
                if not more:
                    break
                cursor, direction = page["cursor_next"], "next"

    # -------------------------------------------------------------- #
    def header_block(self):
        """Report, company, period, comparison, filters, computed at (S-20)."""
        env = self.env
        opts = self.comp.options
        groups = self.comp.column_groups
        filters = []
        if opts.journal_ids:
            filters.append(env._("Journals: %s", ", ".join(env["account.journal"].browse(opts.journal_ids).mapped("code"))))
        if opts.partner_ids:
            filters.append(env._("Partners: %s", ", ".join(env["res.partner"].browse(opts.partner_ids).mapped("display_name"))))
        if opts.include_draft:
            filters.append(env._("Includes draft entries"))
        if opts.unreconciled_only:
            filters.append(env._("Unreconciled only"))
        if opts.search:
            filters.append(env._('Filtered by search: "%s"', opts.search))
        scale_label = {"u": "", "k": env._("Amounts in thousands of %s", self.comp.currency.name),
                       "m": env._("Amounts in millions of %s", self.comp.currency.name)}[self.rounding]
        return [
            (env._("Report"), self.meta["name"]),
            (env._("Company"), ", ".join(self.meta["company_names"])),
            (env._("Period"), groups[0]["label"]),
            (env._("Comparison"), ", ".join(g["label"] for g in groups[1:]) or "—"),
            (env._("Filters"), " · ".join(filter(None, [*filters, scale_label])) or "—"),
            (env._("Computed at"), _now(env)),
        ]

    def file_name(self, extension):
        opts = self.comp.options
        company = self.comp.company.name or ""
        base = f"{self.meta['name']}_{company}_{opts.date_from}_{opts.date_to}"
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in base)
        return f"{safe}.{extension}"

    def scaled(self, value, column):
        if isinstance(value, (int, float)) and column["figure_type"] == "monetary":
            return value / SCALES[self.rounding]
        return value


def _now(env):
    from odoo import fields  # noqa: PLC0415

    return fields.Datetime.to_string(fields.Datetime.context_timestamp(env.user, fields.Datetime.now()))


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #
def write_xlsx(source, path, on_batch=None, rows=None):
    import xlsxwriter  # noqa: PLC0415 - external dependency declared in the manifest

    workbook = xlsxwriter.Workbook(path, {"constant_memory": True, "in_memory": False, "tmpdir": os.path.dirname(path)})
    sheet = workbook.add_worksheet((source.meta["name"] or "Report")[:31])
    digits = source.comp.currency.decimal_places if source.rounding == "u" else (0 if source.rounding == "k" else 1)
    number = "#,##0" + ("." + "0" * digits if digits else "")
    fmt = {
        "label": workbook.add_format({"bold": True}),
        "header": workbook.add_format({"bold": True, "bottom": 1, "align": "center"}),
        "num": workbook.add_format({"num_format": number}),
        "num_bold": workbook.add_format({"num_format": number, "bold": True}),
        "pct": workbook.add_format({"num_format": "0.0%"}),
        "pct_bold": workbook.add_format({"num_format": "0.0%", "bold": True}),
        "text": workbook.add_format({}),
        "text_bold": workbook.add_format({"bold": True}),
        "text_italic": workbook.add_format({"italic": True}),
        "date": workbook.add_format({"num_format": "yyyy-mm-dd"}),
    }
    row = 0
    for label, value in source.header_block():
        sheet.write_string(row, 0, label, fmt["label"])
        sheet.write_string(row, 1, str(value or ""))
        row += 1
    row += 1
    header_row = row
    sheet.set_column(0, 0, 50)
    sheet.set_column(1, len(source.columns), 16)
    sheet.write_string(row, 0, "", fmt["header"])
    for col, column in enumerate(source.columns, start=1):
        label = column["label"] if len(source.comp.column_groups) == 1 else f"{column['group_label']} · {column['label']}"
        sheet.write_string(row, col, label, fmt["header"])
    sheet.freeze_panes(header_row + 1, 1)
    count = 0
    for item in (rows if rows is not None else source.iter_rows(on_batch=on_batch)):
        row += 1
        count += 1
        bold = item["kind"] in ("total", "account", "partner", "journal") or item["group"].get("hl") == 0 and item["kind"] != "detail"
        italic = item["kind"] == "initial"
        level = min(max(item["depth"] - 1, 0), 7)
        sheet.set_row(row, None, None, {"level": level} if level else {})
        # constant_memory flushes a row when the next one starts, but xlsxwriter keeps
        # every set_row() entry: drop the ones already written so memory stays flat
        if row > header_row + 2:
            for registry_name in ("set_rows", "row_sizes"):  # row metadata (no images in the sheet)
                registry = getattr(sheet, registry_name, None)
                if registry is not None:
                    registry.pop(row - 2, None)
        name_fmt = fmt["text_italic"] if italic else (fmt["text_bold"] if bold else fmt["text"])
        sheet.write_string(row, 0, ("    " * (item["depth"] - 1)) + str(item["name"] or ""), name_fmt)
        for col, (value, column) in enumerate(zip(item["values"], source.columns, strict=False), start=1):
            if value is None or value == "":
                continue
            if cell_figure_type(item, col - 1, column) == "percentage" and isinstance(value, (int, float)):
                sheet.write_number(row, col, value, fmt["pct_bold"] if bold else fmt["pct"])
            elif column["figure_type"] in NUMERIC and isinstance(value, (int, float)):
                if column.get("blank_if_zero") and abs(value) < 1e-9:
                    continue
                sheet.write_number(row, col, source.scaled(value, column), fmt["num_bold"] if bold else fmt["num"])
            else:
                sheet.write_string(row, col, str(value))
    workbook.close()
    return count


def write_csv(source, path, on_batch=None, rows=None):
    """UTF-8 with BOM, ``,`` separator, ``.`` decimals, ISO dates (BR-EX-07)."""
    count = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([source.env._("Group code"), source.env._("Group name"), source.env._("Level"),
                         source.env._("Name"), *[c["label"] if len(source.comp.column_groups) == 1
                                                  else f"{c['group_label']} · {c['label']}" for c in source.columns]])
        for item in (rows if rows is not None else source.iter_rows(on_batch=on_batch)):
            group = item["group"]
            values = []
            for value, column in zip(item["values"], source.columns, strict=False):
                if isinstance(value, float):
                    values.append(repr(round(source.scaled(value, column), 6)))
                else:
                    values.append("" if value is None else value)
            writer.writerow([group.get("code") or "", group.get("name") or "", item["depth"], item["name"], *values])
            count += 1
    return count


def render_pdf(source, max_rows):
    """QWeb PDF of the rows (only below the PDF limit, BR-EX-03)."""
    rows = []
    for item in source.iter_rows():
        rows.append(item)
        if len(rows) > max_rows:
            raise ValueError("too_large")
    custom = source.handler._ledgerline_pdf_document(source, rows)
    if custom:
        # a handler (e.g. the Vietnam statutory layout) brings its own document
        report_xmlid, data = custom
    else:
        report_xmlid = "ledgerline_reports.action_report_pdf"
        data = {
            "title": source.meta["name"],
            "header": source.header_block(),
            "columns": [{"label": c["label"], "group_label": c["group_label"], "numeric": c["figure_type"] in NUMERIC}
                        for c in source.columns],
            "rows": [{
                "kind": r["kind"], "depth": r["depth"], "name": r["name"],
                "cells": [_format_cell(source, v, c, cell_figure_type(r, i, c))
                          for i, (v, c) in enumerate(zip(r["values"], source.columns, strict=False))],
            } for r in rows],
        }
    report = source.env.ref(report_xmlid)
    pdf, _type = source.env["ir.actions.report"]._render_qweb_pdf(report, res_ids=[source.comp.report.id], data=data)
    return pdf, len(rows)


def cell_figure_type(item, index, column):
    """The figure type of one cell: its own expression's when it differs from its column's (a rate in an amount
    column, ``ft`` of the payload line), else its column's."""
    types = item.get("ft") or {}
    return types.get(index) or types.get(str(index)) or column["figure_type"]


def _format_cell(source, value, column, figure_type=None):
    from odoo.tools import formatLang  # noqa: PLC0415

    if value is None or value == "":
        return ""
    if figure_type == "percentage" and isinstance(value, (int, float)):
        return formatLang(source.env, value * 100, digits=1) + "%"
    if column["figure_type"] in NUMERIC and isinstance(value, (int, float)):
        if column.get("blank_if_zero") and abs(value) < 1e-9:
            return ""
        digits = source.comp.currency.decimal_places if source.rounding == "u" else (0 if source.rounding == "k" else 1)
        return formatLang(source.env, source.scaled(value, column), digits=digits)
    return str(value)


def temp_path(suffix):
    handle, path = tempfile.mkstemp(prefix="ledgerline_export_", suffix=suffix)
    os.close(handle)
    return path


def csv_text_for_tests(source):
    """Small helper used by tests: CSV content as text."""
    path = temp_path(".csv")
    try:
        write_csv(source, path)
        with open(path, encoding="utf-8-sig") as handle:
            return handle.read()
    finally:
        os.unlink(path)


# --------------------------------------------------------------------------- #
# Spool: rows written to disk batch by batch, so that an interrupted export
# resumes from its last checkpoint (`05` §3.2) and memory stays flat.
# --------------------------------------------------------------------------- #
def spool_write(handle, item):
    handle.write(json.dumps(
        [item["kind"], item["depth"], item["name"], item["values"], item["group"], item.get("ft") or {}],
        separators=(",", ":"), default=str,
    ).encode())
    handle.write(b"\n")


def spool_read(path):
    with open(path, "rb") as handle:
        for raw in handle:
            kind, depth, name, values, group, *rest = json.loads(raw)   # spools written before ``ft``: 5 items
            yield {"kind": kind, "depth": depth, "name": name, "values": values, "group": group,
                   "ft": rest[0] if rest else {}}

