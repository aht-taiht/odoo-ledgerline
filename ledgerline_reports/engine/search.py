# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Server-side search over every detail line (BR-SR-01..03, NFR-U-01).

Case-insensitive; accent-insensitive when the database has ``unaccent``
(``registry.unaccent``), otherwise accent-sensitive (documented limitation).
"""
from __future__ import annotations

from odoo.fields import Domain
from odoo.tools import SQL

from .options import MAX_SEARCH_LENGTH


def clean_needle(needle):
    needle = (needle or "").strip()
    return needle[:MAX_SEARCH_LENGTH]


def like_pattern(needle):
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def matching_account_ids(env, needle, company_ids):
    """Accounts whose code or name contains ``needle`` (for the group lines)."""
    accounts = env["account.account"].with_context(active_test=False)
    domain = Domain("company_ids", "in", list(company_ids)) & (
        Domain("code", "=ilike", like_pattern(needle)) | Domain("name", "ilike", needle)
    )
    return accounts.search(domain).ids


def detail_condition(env, table, needle, company_ids):
    """SQL condition on an ``account_move_line`` alias matching the needle on the
    entry number, label, reference, partner name and account code/name."""
    unaccent = env.registry.unaccent
    pattern = like_pattern(needle)
    alias = table._alias

    def ilike(column_sql):
        return SQL("%s ILIKE %s", unaccent(column_sql), unaccent(SQL("%s", pattern)))

    partner_query = env["res.partner"].with_context(active_test=False)._search(
        Domain("name", "ilike", needle) | Domain("ref", "ilike", needle)
    )
    conditions = [
        ilike(SQL.identifier(alias, "move_name")),
        ilike(SQL.identifier(alias, "name")),
        ilike(SQL.identifier(alias, "ref")),
        SQL("%s IN %s", SQL.identifier(alias, "partner_id"), partner_query.subselect()),
    ]
    account_ids = matching_account_ids(env, needle, company_ids)
    if account_ids:
        conditions.append(SQL("%s = ANY(%s)", SQL.identifier(alias, "account_id"), account_ids))
    return SQL("(%s)", SQL(" OR ").join(conditions))
