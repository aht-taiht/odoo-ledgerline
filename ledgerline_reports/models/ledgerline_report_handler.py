# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import models
from odoo.exceptions import UserError

from ..engine import paging, payload


class LedgerlineReportHandler(models.AbstractModel):
    """Extension interface for specific reports (`05` §3.1.10, F-EN-07).

    A report points to a handler with ``account.report.ledgerline_handler``;
    a third-party module adds a report with ``account.report`` data plus an
    AbstractModel inheriting from this one — the engine is not modified.
    Every hook has a "do nothing" default.
    """

    _name = "ledgerline.report.handler"
    _description = "Ledgerline Report Handler"

    # ------------------------------------------------------------------ #
    # Options
    # ------------------------------------------------------------------ #
    def _ledgerline_search_mode(self):
        """``client``: search filters loaded lines only (definition reports);
        ``server``: search runs on every journal item (detail reports)."""
        return "client"

    def _ledgerline_ignores_comparison(self):
        return False

    def _ledgerline_default_comparison(self, report):
        """``(mode, count)`` applied when the client sends no comparison (``None``: no comparison).

        Statutory statements show the previous year next to the current period;
        an explicit "no comparison" chosen by the user is kept.
        """
        return None

    def _ledgerline_option_specs(self, report):
        """Handler-specific options: ``{key: default}`` (values are JSON scalars)."""
        return {}

    def _ledgerline_clean_extra(self, report, extra):
        """Validate handler options coming from the URL/client (unknown values -> defaults)."""
        return extra

    def _ledgerline_option_choices(self, report):
        """``{key: [(value, label)]}`` shown as dropdowns in the options bar."""
        return {}

    def _ledgerline_extra_domain(self, report, comp):
        """Extra domain applied to every engine reading journal items."""
        return None

    # ------------------------------------------------------------------ #
    # Computation
    # ------------------------------------------------------------------ #
    def _ledgerline_custom_engines(self):
        """``{name: callable(comp, expression) -> {column_group_key: value}}``."""
        return {}

    def _ledgerline_reference_value(self, report, comp, expression):
        """Values of a ``reference`` expression, ``None`` when not supported."""
        return None

    def _ledgerline_compute(self, report, comp):
        """Default: evaluate the ``account.report`` definition."""
        results = comp.evaluate_definition()
        columns, lines = payload.build_definition_lines(comp, results)
        return {
            "columns": columns,
            "lines": lines,
            "warnings": self._ledgerline_control_checks(report, comp, lines),
        }

    def _ledgerline_control_checks(self, report, comp, lines):
        return []

    # ------------------------------------------------------------------ #
    # Header actions (`05` §3.1.10, §17.5.5)
    # ------------------------------------------------------------------ #
    def _ledgerline_header_actions(self, report, comp):
        """Buttons shown in the report control panel: ``[{key, label, primary}]``.

        Clicking calls ``account.report.ledgerline_header_action(options, key)``
        which runs ``_ledgerline_header_action_<key>(report, comp)`` and returns
        an ``ir.actions.*`` dict. A ``primary`` button turns *Export* secondary.
        """
        return []

    def _ledgerline_pdf_document(self, source, rows):
        """Own PDF layout of a report (`05` §3.1.10, ``_ledgerline_pdf_template``).

        ``source`` is the export source (``comp``, ``columns``, ``rounding``...),
        ``rows`` the rows already read in display order. Return ``None`` for the
        generic layout or ``(xmlid of an ir.actions.report, data dict)``.
        """
        return None

    def _ledgerline_line_actions(self, report, comp, line):
        """Row menu actions (⋮) of a dynamic line: ``[{key, label}]``."""
        return []

    # ------------------------------------------------------------------ #
    # Detail lines (keyset pages, BR-PG-01..05)
    # ------------------------------------------------------------------ #
    def _ledgerline_detail_query(self, report, comp, line_id):
        """Detail lines served by SQL.

        Return ``None`` (no detail lines) or a dict::

            {"query": Query on account.move.line (filters already applied),
             "select": [(name, SQL)],         # must include "balance"
             "to_row": callable(row) -> {"id", "v", "m"},
             "running_balance": bool}

        The engine applies the keyset (order ``date, move_name, id``), the
        limit and the signed cursors.
        """
        return None

    def _ledgerline_detail_rows(self, report, comp, line_id, key, direction, limit):
        """Detail lines computed in Python (hook for handlers such as deferrals).

        Return ``None`` to use :meth:`_ledgerline_detail_query`, otherwise
        ``(rows, has_more)`` where rows are ascending dicts with keyset keys
        ``_k_date, _k_name, _k_id``, a ``balance`` and the client fields
        ``id, v, m``; at most ``limit`` rows strictly after (``next``) / before
        (``prev``) ``key``, or the first/last ``limit`` rows. Cursors stay signed
        by the engine.
        """
        return None

    def _ledgerline_page(self, report, comp, line_id, cursor, direction, limit, sort="date"):
        """Generic keyset page: ``{rows, cursor_prev, cursor_next, has_prev, has_next}``."""
        env = self.env
        sort = paging.clean_sort(sort)
        binding = comp.options.digest()
        key, boundary_balance = None, None
        if cursor:
            key, boundary_balance = paging.decode_cursor(env, cursor, line_id, binding, sort)
        if direction in ("next", "prev") and key is None:
            raise UserError(env._("This page link is no longer valid. Reload the report."))

        spec = None
        custom = self._ledgerline_detail_rows(report, comp, line_id, key, direction, limit)
        if custom is not None:
            rows, has_more = custom
            running = True
        else:
            spec = self._ledgerline_detail_query(report, comp, line_id)
            if spec is None:
                raise UserError(env._("This line has no journal items to show."))
            rows, has_more = paging.fetch_page(
                env, spec["query"], spec["select"], direction=direction, limit=limit, cursor_key=key, sort=sort,
            )
            running = spec.get("running_balance", True) and sort == "date"

        if running and direction in ("first", "next"):
            paging.attach_running_balance(rows, direction=direction, start_balance=boundary_balance)
        elif running:
            paging.attach_running_balance(rows, direction=direction, end_balance=boundary_balance)
        else:
            paging.attach_running_balance(rows, direction=direction)

        out_rows = [spec["to_row"](row) if spec else {k: row[k] for k in ("id", "v", "m") if k in row}
                    for row in rows]
        for out, row in zip(out_rows, rows):
            out["rb"] = row.get("rb")

        forward = direction in ("first", "next")
        has_next = has_more if forward else direction == "prev"
        has_prev = direction == "next" if forward else has_more
        cursor_prev = cursor_next = None
        if rows:
            first, last = rows[0], rows[-1]
            rb_before_first = None
            if first.get("rb") is not None:
                rb_before_first = first["rb"] - (first.get("balance") or 0.0)
            cursor_prev = paging.encode_cursor(env, paging.row_key(first), rb_before_first, line_id, binding, sort)
            cursor_next = paging.encode_cursor(env, paging.row_key(last), last.get("rb"), line_id, binding, sort)
        return {
            "line_id": line_id,
            "direction": direction,
            "sort": sort,
            "rows": out_rows,
            "has_prev": bool(has_prev) and bool(rows),
            "has_next": bool(has_next) and bool(rows),
            "cursor_prev": cursor_prev,
            "cursor_next": cursor_next,
        }

    def _ledgerline_iter_details(self, report, comp, line_id, cursor_first, batch=paging.EXPORT_BATCH):
        """All detail rows of a group, batch by batch (exports, `05` §3.2)."""
        page = self._ledgerline_page(report, comp, line_id, cursor_first, "first", batch)
        while True:
            yield page["rows"]
            if not page["has_next"]:
                return
            page = self._ledgerline_page(report, comp, line_id, page["cursor_next"], "next", batch)

    def _ledgerline_first_pages(self, report, comp, groups, limit):
        """First page of several groups (*Unfold all*): ``{line_id: page}``.

        ``groups`` = ``[{"line_id", "cursor"}]``. Default: one keyset page per
        group; handlers override it with a single windowed query.
        """
        return {
            group["line_id"]: self._ledgerline_page(report, comp, group["line_id"], group["cursor"], "first", limit)
            for group in groups
        }

    def _ledgerline_audit_domain(self, report, comp, line_id, column):
        """Journal-item domain behind a figure of a dynamic line, or None."""
        return None
