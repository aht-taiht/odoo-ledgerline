# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Keyset pagination of detail lines with a signed cursor carrying the running
balance (BR-PG-01..07, ADR-T05). Never uses OFFSET.

Default order ``(date, COALESCE(move_name, ''), id)`` — served by the Community
index ``account_move_line (account_id, date)`` + incremental sort. Detail lines
can also be sorted by amount (``balance_desc`` / ``balance_asc``, key
``(balance, id)``); the running balance is then not shown (BR-PG-07).
"""
from __future__ import annotations

import base64
import datetime
import json

from odoo.exceptions import UserError
from odoo.tools import SQL
from odoo.tools.misc import hmac as odoo_hmac

CURSOR_SCOPE = "ledgerline-cursor"
MIN_LIMIT = 20
MAX_LIMIT = 500
EXPORT_BATCH = 10_000
DIRECTIONS = ("first", "next", "prev", "last")
SORTS = ("date", "balance_desc", "balance_asc")


def clamp_limit(limit, default):
    try:
        limit = int(limit or default or 80)
    except (TypeError, ValueError):
        limit = 80
    return max(MIN_LIMIT, min(MAX_LIMIT, limit))


def clean_sort(sort):
    return sort if sort in SORTS else "date"


# --------------------------------------------------------------------------- #
# Cursor
# --------------------------------------------------------------------------- #
def _key_to_json(key):
    return [{"d": part.isoformat()} if isinstance(part, datetime.date) else part for part in key]


def _key_from_json(key):
    return tuple(
        datetime.date.fromisoformat(part["d"]) if isinstance(part, dict) and "d" in part else part
        for part in key
    )


def encode_cursor(env, key, running_balance, group_id, binding, sort="date"):
    """``key`` = sort key of the boundary row; ``None`` for the "first"/"last"
    cursors handed out with the group line (they carry the signed
    opening/closing running balance of the group)."""
    data = {
        "k": _key_to_json(key) if key else None,
        "rb": running_balance,
        "g": group_id,
        "o": binding,
        "s": sort,
    }
    raw = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = odoo_hmac(env(su=True), CURSOR_SCOPE, raw)
    return f"{raw}.{signature}"


def decode_cursor(env, token, group_id, binding, sort="date"):
    """Validate signature and binding (same line, same options, same sort)."""
    try:
        raw, signature = token.rsplit(".", 1)
    except (AttributeError, ValueError):
        raise UserError(env._("This page link is no longer valid. Reload the report.")) from None
    if odoo_hmac(env(su=True), CURSOR_SCOPE, raw) != signature:
        raise UserError(env._("This page link is no longer valid. Reload the report."))
    padded = raw + "=" * (-len(raw) % 4)
    data = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
    if data.get("g") != group_id or data.get("o") != binding:
        raise UserError(env._("The report options changed. Reload the report."))
    if data.get("k") and data.get("s", "date") != sort:
        raise UserError(env._("The sort order changed. Reload the lines."))
    k = data["k"]
    if not k:
        return None, data.get("rb")
    return _key_from_json(k), data.get("rb")


# --------------------------------------------------------------------------- #
# Page fetch
# --------------------------------------------------------------------------- #
def sort_keys(table, sort):
    """``[(name, SQL expression, descending)]`` of the keyset for ``sort``."""
    alias = table._alias
    if sort == "balance_desc":
        return [("_k_balance", SQL.identifier(alias, "balance"), True), ("_k_id", table.id, True)]
    if sort == "balance_asc":
        return [("_k_balance", SQL.identifier(alias, "balance"), False), ("_k_id", table.id, False)]
    return [
        ("_k_date", table.date, False),
        ("_k_name", SQL("COALESCE(%s, '')", SQL.identifier(alias, "move_name")), False),
        ("_k_id", table.id, False),
    ]


def fetch_page(env, query, select, *, direction, limit, cursor_key=None, sort="date"):
    """Run one keyset page on ``query`` (an ORM ``Query`` on account.move.line).

    :param select: list of ``(name, SQL)``; must contain ``balance``.
    :return: ``(rows, has_more)`` with rows in display order (list of dicts).
    """
    table = query.table
    keys = sort_keys(table, sort)
    # "prev"/"last" read backwards then reverse
    backwards = direction in ("prev", "last")
    if cursor_key is not None and direction in ("next", "prev"):
        # all key parts share the same direction, so a row comparison works
        descending = keys[0][2]
        forward_op = "<" if descending else ">"
        op = forward_op if direction == "next" else ("<" if forward_op == ">" else ">")
        query.add_where(SQL(
            "(%s) %s (%s)",
            SQL(", ").join(expr for _n, expr, _d in keys),
            SQL(op),
            SQL(", ").join(SQL("%s", value) for value in cursor_key),
        ))
    order_parts = []
    for _name, expr, descending in keys:
        reverse = descending != backwards
        order_parts.append(SQL("%s %s", expr, SQL("DESC") if reverse else SQL("ASC")))
    query.order = SQL(", ").join(order_parts)
    query.limit = limit + 1
    columns = [SQL("%s AS %s", expr, SQL.identifier(name)) for name, expr, _d in keys]
    if sort != "date":
        columns += [
            SQL("%s AS %s", table.date, SQL.identifier("_k_date")),
            SQL("COALESCE(%s, '') AS %s", SQL.identifier(table._alias, "move_name"), SQL.identifier("_k_name")),
        ]
    columns += [SQL("%s AS %s", expr, SQL.identifier(name)) for name, expr in select]
    rows = env.execute_query_dict(query.select(*columns))
    has_more = len(rows) > limit
    rows = rows[:limit]
    if backwards:
        rows.reverse()
    for row in rows:
        row["_key"] = tuple(row[name] for name, _e, _d in keys)
    return rows, has_more


def attach_running_balance(rows, *, direction, start_balance=None, end_balance=None):
    """Set ``rb`` (balance after the row) on each row.

    ``first``/``next``: from the balance before the first row (``start_balance``).
    ``prev``/``last``: backwards from the balance after the last row (``end_balance``).
    When the needed boundary balance is unknown (None), ``rb`` is None.
    """
    if direction in ("first", "next"):
        if start_balance is None:
            for row in rows:
                row["rb"] = None
            return
        running = start_balance
        for row in rows:
            running += row["balance"] or 0.0
            row["rb"] = running
    else:
        if end_balance is None:
            for row in rows:
                row["rb"] = None
            return
        running = end_balance
        for row in reversed(rows):
            row["rb"] = running
            running -= row["balance"] or 0.0


def row_key(row):
    return row.get("_key") or (row["_k_date"], row["_k_name"], row["_k_id"])
