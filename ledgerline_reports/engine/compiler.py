# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Compilation of an ``account.report`` definition into plain Python data.

Every read of ``account.report*`` fields is centralised here (thin compatibility
layer for future Odoo versions, `05` §11). The result only holds dicts/tuples so
it can be cached per process (``ormcache``) and shared between requests.
"""
from __future__ import annotations

FILTER_FIELDS = (
    "filter_multi_company",
    "filter_date_range",
    "filter_show_draft",
    "filter_unreconciled",
    "filter_unfold_all",
    "filter_hide_0_lines",
    "filter_period_comparison",
    "filter_growth_comparison",
    "filter_journals",
    "filter_hierarchy",
    "filter_account_type",
    "filter_partner",
    "filter_budgets",
)

REPORT_FIELDS = (
    "name", "ledgerline_handler", "country_id", "chart_template", "availability_condition",
    "root_report_id", "variant_report_ids", "section_report_ids", "use_sections",
    "default_opening_date_filter", "load_more_limit", "search_bar", "integer_rounding",
    "only_tax_exigible", "allow_foreign_vat", "groupby", "user_groupby", "line_ids", "column_ids",
    *FILTER_FIELDS,
)

LINE_FIELDS = (
    "name", "code", "parent_id", "hierarchy_level", "groupby", "user_groupby", "foldability",
    "hide_if_zero", "action_id", "print_on_new_page", "sequence", "horizontal_split_side",
)

EXPRESSION_FIELDS = (
    "report_line_id", "label", "engine", "formula", "subformula", "date_scope", "figure_type",
    "blank_if_zero", "green_on_positive", "auditable",
)

COLUMN_FIELDS = ("name", "expression_label", "figure_type", "blank_if_zero", "sortable", "sequence")


def _m2o(value):
    return value[0] if value else False


def _groupby(value):
    if not value:
        return ()
    return tuple(part.strip() for part in value.split(",") if part.strip())


def compile_report(report):
    """``report``: a single ``account.report`` record (sudo, correct lang)."""
    report.ensure_one()
    [rep] = report.read(list(REPORT_FIELDS))
    lines = report.env["account.report.line"].browse(rep["line_ids"]).sorted(lambda l: (l.sequence, l.id))
    line_values = lines.read(list(LINE_FIELDS))
    expressions = lines.expression_ids
    expression_values = expressions.read(list(EXPRESSION_FIELDS))
    column_values = report.env["account.report.column"].browse(rep["column_ids"]).read(list(COLUMN_FIELDS))
    column_values.sort(key=lambda c: (c["sequence"] or 0, c["id"]))

    report_groupby = _groupby(rep["user_groupby"] or rep["groupby"])
    compiled_lines = []
    children = {}
    code_line = {}
    for line in line_values:
        parent_id = _m2o(line["parent_id"])
        children.setdefault(parent_id, []).append(line["id"])
        if line["code"]:
            code_line[line["code"]] = line["id"]
        compiled_lines.append({
            "id": line["id"],
            "code": line["code"] or False,
            "name": line["name"],
            "parent_id": parent_id,
            "level": line["hierarchy_level"] or 0,
            "own_groupby": _groupby(line["user_groupby"] or line["groupby"]),
            "foldability": line["foldability"] or "always_unfolded",
            "hide_if_zero": line["hide_if_zero"],
            "action_id": _m2o(line["action_id"]),
            "print_on_new_page": line["print_on_new_page"],
            "split_side": line["horizontal_split_side"] or False,
        })

    line_expr = {}
    compiled_expressions = {}
    for expr in expression_values:
        line_id = _m2o(expr["report_line_id"])
        line_expr.setdefault(line_id, {})[expr["label"]] = expr["id"]
        compiled_expressions[expr["id"]] = {
            "id": expr["id"],
            "line_id": line_id,
            "label": expr["label"],
            "engine": expr["engine"],
            "formula": (expr["formula"] or "").strip(),
            "subformula": (expr["subformula"] or "").strip() if expr["subformula"] else "",
            "date_scope": expr["date_scope"] or "strict_range",
            "figure_type": expr["figure_type"] or False,
            "blank_if_zero": expr["blank_if_zero"],
            "green_on_positive": expr["green_on_positive"],
            "auditable": expr["auditable"],
        }

    for line in compiled_lines:
        line["children"] = tuple(children.get(line["id"], ()))
        groupby = line["own_groupby"]
        engines = {compiled_expressions[e]["engine"] for e in line_expr.get(line["id"], {}).values()}
        if not groupby and report_groupby and not line["children"] and engines - {"aggregation", "external", "text"}:
            groupby = report_groupby
        line["groupby"] = groupby

    return {
        "id": report.id,
        "name": rep["name"],
        "handler": rep["ledgerline_handler"] or False,
        "country_id": _m2o(rep["country_id"]),
        "chart_template": rep["chart_template"] or False,
        "availability_condition": rep["availability_condition"] or "always",
        "root_report_id": _m2o(rep["root_report_id"]),
        "variant_ids": tuple(rep["variant_report_ids"]),
        "section_ids": tuple(rep["section_report_ids"]),
        "use_sections": rep["use_sections"],
        "default_opening_date_filter": rep["default_opening_date_filter"] or "this_month",
        "load_more_limit": rep["load_more_limit"] or 80,
        "search_bar": rep["search_bar"],
        "integer_rounding": rep["integer_rounding"] or False,
        "only_tax_exigible": rep["only_tax_exigible"],
        "allow_foreign_vat": rep["allow_foreign_vat"],
        "filters": {name[len("filter_"):]: rep[name] for name in FILTER_FIELDS},
        "columns": tuple(
            {
                "id": col["id"],
                "name": col["name"],
                "expression_label": col["expression_label"],
                "figure_type": col["figure_type"] or "monetary",
                "blank_if_zero": col["blank_if_zero"],
                "sortable": col["sortable"],
            }
            for col in column_values
        ),
        "lines": tuple(compiled_lines),
        "line_index": {line["id"]: idx for idx, line in enumerate(compiled_lines)},
        "root_line_ids": tuple(children.get(False, ())),
        "expressions": compiled_expressions,
        "line_expr": line_expr,
        "code_line": code_line,
    }
