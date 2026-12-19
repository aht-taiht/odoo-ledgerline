# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Build payload lines/columns from definition results (`05` §3.1.1 step 7, §3.1.5).

Line ids are stable and chosen by Ledgerline: ``L<report_line_id>`` for
definition lines, ``L12/account_id:45[/partner_id:7]`` for group-by lines.
Values are raw floats in company currency; the client formats them.
"""
from __future__ import annotations

from collections import defaultdict

NUMERIC_TYPES = ("monetary", "integer", "float", "percentage")


def definition_columns(comp):
    columns = []
    for group in comp.column_groups:
        for col in comp.compiled["columns"]:
            columns.append({
                "key": f"{group['key']}:{col['expression_label']}",
                "label": col["name"],
                "group_key": group["key"],
                "group_label": group["label"],
                "expression_label": col["expression_label"],
                "figure_type": col["figure_type"],
                "blank_if_zero": col["blank_if_zero"],
                "sortable": col["sortable"],
            })
    return columns


def _group_labels(env, groupby, keys):
    """Display names of group-by values, read in batch (one read per field)."""
    aml_fields = env["account.move.line"]._fields
    labels = {}
    for position, fname in enumerate(groupby):
        field = aml_fields[fname]
        values = {key[position] for key in keys if key[position] is not None}
        if field.type == "many2one":
            # sudo: names only, the figures were already filtered by access rules
            records = env[field.comodel_name].sudo().with_context(active_test=False).browse(  # sudo: names only
                list(values))
            names = {rec.id: rec.display_name for rec in records.exists()}
        elif field.type == "selection":
            selection = dict(field._description_selection(env))
            names = {v: selection.get(v, v) for v in values}
        else:
            names = {v: str(v) for v in values}
        labels[fname] = names
    return labels


def build_definition_lines(comp, results):
    """Return the payload line list of a definition-based report."""
    compiled = comp.compiled
    env = comp.env
    report_id = compiled["id"]
    columns = definition_columns(comp)
    lines_out = []

    def cell(line_id, column):
        expr_id = compiled["line_expr"].get(line_id, {}).get(column["expression_label"])
        if not expr_id:
            return None, None, None
        inst = (report_id, expr_id, None)
        expr = compiled["expressions"][expr_id]
        value = results.get(inst, column["group_key"])
        flags = results.flags.get(inst, {}).get(column["group_key"], [])
        return expr, value, flags

    def numeric_zero(values):
        return all((v is None or v == "" or (isinstance(v, (int, float)) and comp.is_zero(v))) for v in values)

    def emit_line(line, depth, parent):
        line_id = line["id"]
        values, flags, audit, explain, editable, types = [], {}, [], {}, {}, {}
        has_groups = bool(line["groupby"]) and line["foldability"] != "never_unfolded"
        group_values = defaultdict(lambda: [None] * len(columns))
        for idx, column in enumerate(columns):
            expr, value, cell_flags = cell(line_id, column)
            if expr is None:
                values.append(None)
                audit.append(False)
                continue
            total = value["total"]
            values.append(total)
            if expr["figure_type"] and expr["figure_type"] != column["figure_type"]:
                types[idx] = expr["figure_type"]   # a rate in an amount column: shown as a rate
            if cell_flags:
                flags[idx] = [list(f) for f in cell_flags]
            audit.append(bool(expr["auditable"]) and expr["engine"] in ("domain", "account_codes", "tax_tags"))
            if expr["engine"] == "aggregation":
                explain[idx] = True
            if expr["engine"] == "external" and "editable" in (expr["subformula"] or "") and not line["groupby"]:
                editable[idx] = expr["figure_type"] or column["figure_type"]
            if has_groups:
                for gkey, gvalue in value["groups"].items():
                    group_values[gkey][idx] = gvalue
        node_id = f"L{line_id}"
        entry = {
            "id": node_id,
            "parent": parent,
            "name": line["name"],
            "code": line["code"],
            "depth": depth,
            "hl": line["level"],
            "kind": "line",
            "v": values,
            "fl": flags,
            "audit": audit,
            "foldable": False,
            "action_id": line["action_id"],
            "explain": explain,
            "edit": editable,
            "ft": types,
        }
        lines_out.append(entry)
        child_entries = []
        if has_groups and group_values:
            entry["foldable"] = True
            child_entries = emit_groups(line, node_id, depth + 1, group_values)
        for child_id in line["children"]:
            child = compiled["lines"][compiled["line_index"][child_id]]
            child_entries += emit_line(child, depth + 1, node_id)
        if line["foldability"] == "foldable" and line["children"]:
            entry["foldable"] = True
        if line["hide_if_zero"] and numeric_zero(values) and all(c.get("_zero") for c in child_entries if c["parent"] == node_id):
            # hide line and descendants (BR-EN-12)
            drop = {node_id}
            for c in child_entries:
                drop.add(c["id"])
            lines_out[:] = [ln for ln in lines_out if ln["id"] not in drop]
            return []
        entry["_zero"] = numeric_zero(values)
        return [entry, *child_entries]

    def emit_groups(line, parent_id, depth, group_values):
        groupby = line["groupby"]
        labels = _group_labels(env, groupby, group_values.keys())
        out = []

        def walk(level, prefix, keys, parent, d):
            fname = groupby[level]
            buckets = defaultdict(list)
            for key in keys:
                buckets[key[level]].append(key)
            ordered = sorted(buckets, key=lambda v: (labels[fname].get(v, "") if v is not None else "￿"))
            for value in ordered:
                sub_keys = buckets[value]
                node_id = f"{parent}/{fname}:{value if value is not None else 'none'}"
                summed = [None] * len(columns)
                for key in sub_keys:
                    for idx, v in enumerate(group_values[key]):
                        if isinstance(v, (int, float)):
                            summed[idx] = (summed[idx] or 0.0) + v
                name = labels[fname].get(value) if value is not None else comp.env._("Undefined")
                entry = {
                    "id": node_id,
                    "parent": parent,
                    "name": name,
                    "depth": d,
                    "hl": line["level"] + 1 + level,
                    "kind": "group",
                    "v": summed,
                    "fl": {},
                    "audit": [isinstance(v, (int, float)) for v in summed],
                    "foldable": level + 1 < len(groupby),
                    "_zero": numeric_zero(summed),
                }
                lines_out.append(entry)
                out.append(entry)
                if level + 1 < len(groupby):
                    walk(level + 1, (*prefix, value), sub_keys, node_id, d + 1)

        walk(0, (), list(group_values), parent_id, depth)
        return out

    for root_id in compiled["root_line_ids"]:
        root = compiled["lines"][compiled["line_index"][root_id]]
        emit_line(root, 1, None)

    for entry in lines_out:
        entry.pop("_zero", None)
    return columns, lines_out
