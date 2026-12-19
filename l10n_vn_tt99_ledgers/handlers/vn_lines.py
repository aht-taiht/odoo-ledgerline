# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Group and total lines of the books that build their own lines (registers, special journals)."""
from odoo.addons.ledgerline_reports.engine import paging


def group_line(env, comp, line_id, *, name, code, kind, values, count, audit=None):
    binding = comp.options.digest()
    return {
        "id": line_id, "parent": None, "name": name, "code": code, "depth": 1, "hl": 1, "kind": kind, "v": values,
        "fl": {}, "audit": audit or [False] * len(values), "foldable": bool(count),
        "group": {
            "count": count, "initial": None,
            "cursor_first": paging.encode_cursor(env, None, None, line_id, binding),
            "cursor_last": paging.encode_cursor(env, None, None, line_id, binding),
        },
    }


def total_line(env, line_id, values):
    return {
        "id": line_id, "parent": None, "name": env._("Total"), "depth": 1, "hl": 0, "kind": "total", "v": values,
        "fl": {}, "audit": [False] * len(values), "foldable": False,
    }


def first_pages(handler, report, comp, groups, limit):
    """The first page of each group, one keyset query per group (these books have no windowed variant)."""
    return {
        group["line_id"]: handler._ledgerline_page(report, comp, group["line_id"], group["cursor"], "first", limit)
        for group in groups
    }


def book_form(env, title, short_name, landscape=False, numbered=True):
    """The head of the statutory print of a book (S-series): form number, title and the legal line."""
    return {
        "title": title,
        "number": env._("Form No. %(code)s", code=short_name) if numbered else "",
        "legal": env._("(Issued under Circular No. 99/2025/TT-BTC dated 27/10/2025 of the Ministry of Finance)"),
        "short_name": short_name,
        "period": "range",
        "landscape": landscape,
    }
