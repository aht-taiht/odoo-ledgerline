# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Fetch units: every unit is one database round trip whatever the number of
periods and date scopes (`05` §3.1.2). Queries are always built from
``account.move.line._search(domain)`` so access rules of every module apply
(ADR-T19), then ``SELECT/GROUP BY`` is added with ``SQL`` objects.
"""
from __future__ import annotations

from collections import defaultdict

from odoo.tools import SQL


def _bounds_sql(segments, date_sql):
    if not segments.bounds:
        return SQL("0")
    return SQL("width_bucket(%s, %s::date[])", date_sql, list(segments.bounds))


def _groupby_sql(table, groupby):
    """SQL expressions for group-by fields of account.move.line (stored columns)."""
    return [SQL.identifier(table._alias, fname) for fname in groupby]


def account_segment_rows(env, query, segments, groupby=(), with_company=False):
    """``{(company_id|None, account_id, groupkey): {segment: [balance, debit, credit, count]}}``"""
    table = query.table
    seg_sql = _bounds_sql(segments, table.date)
    keys = [SQL.identifier(table._alias, "account_id")]
    if with_company:
        keys.append(SQL.identifier(table._alias, "company_id"))
    keys += _groupby_sql(table, groupby)
    query.groupby = SQL(", ").join([*keys, SQL("seg")])
    sql = query.select(
        *keys,
        SQL("%s AS seg", seg_sql),
        SQL("SUM(%s)", SQL.identifier(table._alias, "balance")),
        SQL("SUM(%s)", SQL.identifier(table._alias, "debit")),
        SQL("SUM(%s)", SQL.identifier(table._alias, "credit")),
        SQL("COUNT(*)"),
    )
    result = defaultdict(dict)
    width = len(groupby)
    for row in env.execute_query(sql):
        account_id = row[0]
        offset = 1
        company_id = None
        if with_company:
            company_id = row[1]
            offset = 2
        groupkey = tuple(row[offset:offset + width])
        seg, balance, debit, credit, count = row[offset + width:]
        result[(company_id, account_id, groupkey)][seg] = [balance or 0.0, debit or 0.0, credit or 0.0, count]
    return result


def domain_rows(env, queries, segments, groupby=()):
    """One ``UNION ALL`` round trip for several domain queries.

    :param queries: ``{key: Query}``
    :return: ``{key: {groupkey: {segment: [balance, count]}}}``
    """
    selects = []
    for key, query in queries.items():
        table = query.table
        gb = _groupby_sql(table, groupby)
        query.groupby = SQL(", ").join([*gb, SQL("seg")]) if gb else SQL("seg")
        selects.append(query.select(
            SQL("%s::int AS k", key),
            *gb,
            SQL("%s AS seg", _bounds_sql(segments, table.date)),
            SQL("SUM(%s)", SQL.identifier(table._alias, "balance")),
            SQL("COUNT(*)"),
        ))
    result = defaultdict(lambda: defaultdict(dict))
    if not selects:
        return result
    width = len(groupby)
    sql = SQL(" UNION ALL ").join(SQL("(%s)", s) for s in selects)
    for row in env.execute_query(sql):
        key = row[0]
        groupkey = tuple(row[1:1 + width])
        seg, balance, count = row[1 + width:]
        result[key][groupkey][seg] = [balance or 0.0, count]
    return result


def tax_tag_rows(env, query, segments, tag_ids, groupby=()):
    """``{tag_id: {groupkey: {segment: balance}}}`` — one query for every tag."""
    result = defaultdict(lambda: defaultdict(dict))
    if not tag_ids:
        return result
    aml = env["account.move.line"]
    field = aml._fields["tax_tag_ids"]
    table = query.table
    rel_alias = "ledgerline_tag_rel"
    query.add_join(
        "JOIN", rel_alias, SQL.identifier(field.relation),
        SQL("%s = %s AND %s = ANY(%s)",
            SQL.identifier(rel_alias, field.column1), SQL.identifier(table._alias, "id"),
            SQL.identifier(rel_alias, field.column2), list(tag_ids)),
    )
    gb = _groupby_sql(table, groupby)
    tag_col = SQL.identifier(rel_alias, field.column2)
    query.groupby = SQL(", ").join([tag_col, *gb, SQL("seg")])
    sql = query.select(
        tag_col,
        *gb,
        SQL("%s AS seg", _bounds_sql(segments, table.date)),
        SQL("SUM(%s)", SQL.identifier(table._alias, "balance")),
    )
    width = len(groupby)
    for row in env.execute_query(sql):
        tag_id = row[0]
        groupkey = tuple(row[1:1 + width])
        seg, balance = row[1 + width:]
        result[tag_id][groupkey][seg] = balance or 0.0
    return result
