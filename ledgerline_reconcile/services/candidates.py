# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Open items that can be matched with a bank transaction (BR-BK-02, `05` §3.3.2).

Domain = Community ``_get_default_amls_matching_domain`` + the user's search. Ranking in SQL:
(1) entry number / reference / payment reference found in the label, (2) same open amount,
(3) same partner, (4) closest date. Keyset pages of 40 items.
"""
import json
import re

from odoo.fields import Domain
from odoo.tools import SQL

TOKEN_RE = re.compile(r"[\w/\-.]{4,}", re.UNICODE)
PAGE_SIZE = 40


def label_tokens(st_line):
    """Words of 4+ characters of the label and transaction details (BR-AM-05)."""
    texts = [st_line.payment_ref or ""]
    details = st_line.transaction_details
    if details:
        texts.append(details if isinstance(details, str) else json.dumps(details, ensure_ascii=False))
    tokens = set()
    for text in texts:
        for token in TOKEN_RE.findall(text):
            token = token.strip(".-/")
            if len(token) >= 4:
                tokens.add(token)
                tokens.add(token.upper())
    return sorted(tokens)


def search_domain(env, search):
    """Free-text search of the Match tab: number, reference, label, partner or amount."""
    search = (search or "").strip()
    if not search:
        return Domain.TRUE
    domain = (
        Domain("move_name", "ilike", search)
        | Domain("ref", "ilike", search)
        | Domain("name", "ilike", search)
        | Domain("partner_id.name", "ilike", search)
        | Domain("move_id.payment_reference", "ilike", search)
    )
    amount = search.replace(",", "").replace(" ", "")
    try:
        value = float(amount)
    except ValueError:
        value = None
    if value is not None:
        domain |= Domain("amount_residual_currency", "in", [value, -value]) | Domain("amount_residual", "in", [value, -value])
    return domain


def candidates_query(st_line, *, search=None, partner=None, exclude_ids=(), extra_domain=None, rank_partner=None,
                     ref_only=False, likely_only=False, amount_only=False):
    """SQL selecting (id, score, rank flags, date distance) of the candidates — record rules applied."""
    env = st_line.env
    Aml = env["account.move.line"]
    domain = Domain(st_line._get_default_amls_matching_domain()) & search_domain(env, search)
    if partner:
        domain &= Domain("partner_id", "child_of", partner.commercial_partner_id.id)
    if exclude_ids:
        domain &= Domain("id", "not in", list(exclude_ids))
    if extra_domain:
        domain &= Domain(extra_domain)
    query = Aml._search(domain)
    t = query.table
    move = t._join("move_id")
    tokens = label_tokens(st_line)
    # Open amount of the transaction (transaction / company currency), counterpart sign.
    from .reconcile_service import BankReconcileService
    service = BankReconcileService(st_line)
    open_ac, open_bal = service.target_ac, service.target_bal
    partner_id = (rank_partner or st_line.partner_id).commercial_partner_id.id or 0
    tokens = tokens or ["\x00"]
    ref_match = SQL(
        "(%s = ANY(%s) OR %s = ANY(%s) OR %s = ANY(%s))",
        t.move_name, tokens, t.ref, tokens, move.payment_reference, tokens,
    )
    amount_match = SQL(
        "((%s = %s AND ROUND((%s + %s)::numeric, 6) = 0) OR ROUND((%s + %s)::numeric, 6) = 0)",
        t.currency_id, service.currency.id, t.amount_residual_currency, open_ac, t.amount_residual, open_bal,
    )
    # No partner on the transaction is not "the same partner" as an item without partner (F-23)
    partner_match = SQL("(%s = %s)", t.partner_id, partner_id) if partner_id else SQL("FALSE")
    # ``ref`` / ``payment_reference`` are trigram-indexed: an equality lookup costs ~40 ms per call, so only
    # the words that contain a digit (invoice numbers, payment references) are looked up there. The
    # entry number (``move_name``, btree) is looked up with every word.
    ref_tokens = [token for token in tokens if any(char.isdigit() for char in token)]
    if ref_only or likely_only:
        branches = [SQL("SELECT id FROM account_move_line WHERE move_name = ANY(%s)", tokens)]
        if ref_tokens:
            branches.append(SQL("SELECT id FROM account_move_line WHERE ref = ANY(%s)", ref_tokens))
            branches.append(SQL(
                "SELECT l.id FROM account_move_line l JOIN account_move m ON m.id = l.move_id "
                "WHERE m.payment_reference = ANY(%s)", ref_tokens))
        if likely_only:
            # Default list without partner nor search: items found by reference or with the same open
            # amount only (index lookups); typing in the search box searches every open item.
            branches.append(SQL(
                "SELECT id FROM account_move_line WHERE reconciled IS NOT TRUE AND amount_residual_currency = %s",
                -open_ac))
        query.add_where(SQL("%s IN (%s)", t.id, SQL(" UNION ").join(branches)))
    if amount_only:
        # Only items with exactly the open amount of the transaction (auto-match suggestion of a partner
        # that has thousands of open items): index lookup on the open amount instead of ranking them all.
        branches = [SQL("SELECT id FROM account_move_line WHERE reconciled IS NOT TRUE AND amount_residual_currency = %s",
                        -open_ac)]
        if service.currency != service.company_currency:
            branches.append(SQL("SELECT id FROM account_move_line WHERE reconciled IS NOT TRUE AND amount_residual = %s "
                                "AND partner_id IS NOT NULL", -open_bal))
        query.add_where(SQL("%s IN (%s)", t.id, SQL(" UNION ").join(branches)))
    date_dist = SQL("ABS(%s - %s::date)", t.date, st_line.date)
    return query, ref_match, amount_match, partner_match, date_dist


def fetch_candidates(st_line, *, search=None, partner=None, cursor=None, limit=PAGE_SIZE, exclude_ids=(), extra_domain=None,
                     rank_partner=None, ref_only=False, likely_only=False, amount_only=False, with_total=None):
    """One keyset page of ranked candidates.

    :return: (rows, next_cursor) — rows: dicts {id, score, ref_match, amount_match, partner_match}
    """
    env = st_line.env
    query, ref_match, amount_match, partner_match, date_dist = candidates_query(
        st_line, search=search, partner=partner, exclude_ids=exclude_ids, extra_domain=extra_domain,
        rank_partner=rank_partner, ref_only=ref_only, likely_only=likely_only, amount_only=amount_only)
    inner = query.select(
        SQL("%s AS id", query.table.id),
        SQL("(CASE WHEN %s THEN 4 ELSE 0 END + CASE WHEN %s THEN 2 ELSE 0 END + CASE WHEN %s THEN 1 ELSE 0 END) AS score",
            ref_match, amount_match, partner_match),
        SQL("%s AS ref_match", ref_match),
        SQL("%s AS amount_match", amount_match),
        SQL("%s AS partner_match", partner_match),
        SQL("%s AS dist", date_dist),
    )
    where = SQL("TRUE")
    if cursor:
        score, dist, last_id = cursor
        where = SQL("(-c.score, c.dist, -c.id) > (%s, %s, %s)", -int(score), int(dist), -int(last_id))
    sql = SQL(
        "SELECT c.id, c.score, c.ref_match, c.amount_match, c.partner_match, c.dist FROM (%s) c WHERE %s "
        "ORDER BY c.score DESC, c.dist, c.id DESC LIMIT %s",
        inner, where, limit + 1,
    )
    rows = env.execute_query_dict(sql)
    total = None
    if with_total:
        total = env.execute_query(SQL("SELECT COUNT(*) FROM (%s) c", query.select(SQL("1"))))[0][0]
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = [last["score"], last["dist"], last["id"]]
    if with_total is not None:
        return rows, next_cursor, total
    return rows, next_cursor


def reason_codes(row):
    reasons = []
    if row.get("ref_match"):
        reasons.append("number_in_label")
    if row.get("amount_match") and row.get("partner_match"):
        reasons.append("same_amount_partner")
    elif row.get("amount_match"):
        reasons.append("same_amount")
    elif row.get("partner_match"):
        reasons.append("same_partner")
    return reasons
