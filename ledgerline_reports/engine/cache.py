# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Shared result cache (BR-CA-01..05, NFR-P-14, ADR-T06).

Validity does not rely on a hot "counter" row: every database transaction that
changes the ledger writes one ``ledgerline_ledger_change(company_id, txid)`` row
in a precommit hook. A cache entry stores the ``pg_current_snapshot()`` of the
computation; it is valid while no change row of its companies is invisible to
that snapshot (correct even when a posting transaction started before the
computation and commits after it).
"""
from __future__ import annotations

import gzip
from contextlib import contextmanager
import hashlib
import json
import logging

import psycopg2

from odoo.addons.base.models.ir_access import IN_SELECTION
from odoo.fields import Domain
from odoo.modules import module as odoo_module
from odoo.tools import SQL
from odoo.tools.safe_eval import safe_eval

from .options import PAYLOAD_VERSION

_logger = logging.getLogger(__name__)

TTL_HOURS = 24
SLACK_MINUTES = 15
MAX_ENTRIES_PER_COMPANY = 200
MAX_BYTES_PER_COMPANY = 50 * 1024 * 1024


def make_key(*, report_id, options_key, company_ids, lang, permission_fingerprint, definition_versions):
    raw = json.dumps(
        [PAYLOAD_VERSION, report_id, options_key, sorted(company_ids), lang,
         permission_fingerprint, definition_versions],
        sort_keys=True, default=str,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


# Models whose records the reports read through the rules of the reader (the engine and the handlers of the
# localisations): their standard rules are part of the cache key. Names of partners, products and companies are read
# in sudo, so their rules do not shape the figures. Standard rules of other models (a user reads their own
# res.users...) would make every entry personal for nothing; rules added on the database count on every model.
LEDGER_MODELS = frozenset({
    "account.move.line", "account.move", "account.account", "account.account.tag", "account.journal", "account.tax",
    "account.bank.statement", "account.bank.statement.line", "account.report.external.value",
    "account.analytic.line", "account.analytic.account", "stock.move",
    "l10n_vn_tt99.counterpart.pair", "l10n_vn_tt99.account.tag", "ledgerline.vn.cashflow.map", "ledgerline.deferral.batch",
})
ANY_OPERATORS = frozenset({"any", "not any", "any!", "not any!"})
TREE_OPERATORS = frozenset({"child_of", "parent_of"})
ID_OPERATORS = frozenset({"=", "!=", "in", "not in"})
COMPANY_TREE_FIELDS = frozenset({"id", "parent_id", "parent_path"})


def _tracked_fields():
    """``{model: fields}`` whose changes write a ledger change row: the sets the invalidation hooks use."""
    from ..models.account_move import LEDGER_MOVE_FIELDS  # noqa: PLC0415 - models import this module
    from ..models.account_move_line import LEDGER_LINE_FIELDS  # noqa: PLC0415
    return {"account.move": frozenset(LEDGER_MOVE_FIELDS), "account.move.line": frozenset(LEDGER_LINE_FIELDS)}


def _company_scope(cond):
    """A condition on a company field that only reads ids or the company tree (Odoo 20 refuses to change it)."""
    if cond.operator in ID_OPERATORS or cond.operator in TREE_OPERATORS:
        return True
    return cond.operator in ANY_OPERATORS and isinstance(cond.value, Domain) and all(
        sub.field_expr in COMPANY_TREE_FIELDS and sub.operator not in ANY_OPERATORS
        for sub in cond.value.iter_conditions())


def _local(model, domain, tracked, depth=0):
    """Whether ``domain`` (optimized for ``model``) decides only from data whose changes the cache follows: the id of
    the record, its company scope, the fields whose changes mark the ledger as changed, or the parent record of an
    ``_inherits`` link (never changes) under the same conditions. Anything else, or anything not recognised, is not
    local: fail closed."""
    for cond in domain.iter_conditions():
        name, operator = cond.field_expr, cond.operator
        field = model._fields.get(name)
        if field is None:
            return False
        if name == "id" and operator in ID_OPERATORS:
            continue
        if getattr(field, "comodel_name", None) == "res.company":
            if _company_scope(cond):
                continue
            return False
        if operator in ANY_OPERATORS:
            if depth or field.type != "many2one" or name not in model._inherits.values() \
                    or not isinstance(cond.value, Domain) \
                    or not _local(model.env[field.comodel_name], cond.value, tracked, depth + 1):
                return False
            continue
        if operator in TREE_OPERATORS or name not in tracked.get(model._name, ()):
            return False
    return True


def permission_fingerprint(env):
    """Effective groups + allowed companies + read rules of the user, as evaluated for them (BR-SEC-06); ``None``
    when the figures of this user must not be cached at all.

    All groups are used (not only accounting ones): record rules of any module may depend on any group. The groups
    alone are not enough: a rule may depend on the user (``user.id``) or change after the figures were cached, so the
    read domain evaluated for the user is part of the key, for the ledger models and for every model with a rule
    added on the database; users whose rules evaluate the same still share entries. A computation in sudo ignores
    the rules and never shares an entry with a reader. Each of those rules must decide only from data whose changes
    the cache follows (see ``_local``): a rule that reads anything else keeps its text while its result changes, so
    the figures of a reader under such a rule are never cached.
    """
    groups = sorted(env.user._get_group_ids())
    companies = sorted(env.user.company_ids.ids)
    rules = []
    if not env.su:
        IrAccess = env["ir.access"]
        applicable, read_operations = {*groups, False}, IN_SELECTION["read"]
        ruled = {}
        for model, infos in IrAccess._get_all_access().items():
            infos = [info for info in infos if info.operation in read_operations and info.group_id in applicable]
            if model in env and any(info.domain for info in infos):
                ruled[model] = infos
        all_ids = [info.id for infos in ruled.values() for info in infos if info.domain]
        custom = set(IrAccess.sudo().search([("id", "in", all_ids), ("is_standard", "=", False)]).ids) if all_ids else set()
        tracked = _tracked_fields()
        context = None
        for model_name in sorted(ruled):
            infos = ruled[model_name]
            if model_name not in LEDGER_MODELS and not any(info.id in custom for info in infos):
                continue
            model = env[model_name]
            permissions, restrictions = [], []
            for info in infos:
                domain = info.domain
                try:
                    if not domain:
                        domain = Domain.TRUE
                    elif not isinstance(domain, Domain):
                        context = context or IrAccess._eval_context()
                        domain = Domain(safe_eval(domain, context))
                    domain = domain.optimize(model)
                except Exception:  # noqa: BLE001 - a rule we cannot read is a rule we cannot trust the cache with
                    _logger.info("Ledgerline cache: read rule %s on %s not classified, no cache", info.id, model_name)
                    return None
                (permissions if info.group_id else restrictions).append(domain)
            # Permissions are OR-ed: one without condition (the accounting groups have one) makes the others moot.
            # Restrictions are AND-ed: each of them must be local.
            checked = restrictions if any(d.is_true() for d in permissions) else permissions + restrictions
            if not all(_local(model, domain, tracked) for domain in checked):
                return None
            rules.append([model_name, str(model._access_domain("read"))])
    raw = json.dumps([groups, companies, bool(env.su), rules])
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def snapshot_marker(cr):
    """``(snapshot, own_txid, now)`` of the current transaction, taken *before* reading the ledger."""
    cr.execute(SQL("SELECT pg_current_snapshot()::text, pg_current_xact_id_if_assigned()::text, clock_timestamp() AT TIME ZONE 'UTC'"))
    return cr.fetchone()


class CacheHit(tuple):
    """``(entry_id, payload, computed_at, state)`` + ``needs_touch``: the LRU
    timestamp is refreshed at most every 10 minutes (no write on most hits)."""

    def __new__(cls, entry_id, payload, computed_at, state, needs_touch):
        hit = super().__new__(cls, (entry_id, payload, computed_at, state))
        hit.needs_touch = needs_touch
        return hit


def lookup(cr, key, company_ids):
    """Return ``(payload, computed_at, state)`` or None; state is fresh|stale."""
    cr.execute(SQL(
        """SELECT e.id, e.payload, e.computed_at,
                  e.last_hit_at < (now() AT TIME ZONE 'UTC') - interval '10 minutes' AS needs_touch,
                  NOT EXISTS (
                      SELECT 1 FROM ledgerline_ledger_change c
                       WHERE c.company_id = ANY(%(companies)s)
                         AND c.changed_at >= e.computed_at - make_interval(mins => %(slack)s)
                         AND (c.changed_at > e.computed_at
                              OR (NOT pg_visible_in_snapshot(c.txid::xid8, e.snapshot::pg_snapshot)
                                  AND c.txid IS DISTINCT FROM e.own_txid))
                  ) AS valid
             FROM ledgerline_report_cache e
            WHERE e.key = %(key)s
              AND e.computed_at > (now() AT TIME ZONE 'UTC') - make_interval(hours => %(ttl)s)""",
        companies=list(company_ids), slack=SLACK_MINUTES, key=key, ttl=TTL_HOURS,
    ))
    row = cr.fetchone()
    if not row:
        return None
    entry_id, blob, computed_at, needs_touch, valid = row
    try:
        payload = json.loads(gzip.decompress(bytes(blob)).decode())
    except (OSError, ValueError):
        return None
    return CacheHit(entry_id, payload, computed_at, "fresh" if valid else "stale", bool(needs_touch))


def _cursor(registry, cr):
    """Independent cursor, or a savepoint of the current one in test mode (the
    test transaction is never committed, so another connection would not see
    its companies/reports)."""
    @contextmanager
    def savepoint_cursor():
        with cr.savepoint(flush=False):
            yield cr

    if odoo_module.current_test is not None:
        # read-only request cursor under test: no independent cursor available
        return None if getattr(cr, "readonly", False) else savepoint_cursor()
    return registry.cursor()


def store(registry, request_cr, *, key, report_id, company_id, company_ids, marker, payload, definition_version):
    """Write the entry with an independent cursor (failure never breaks the report)."""
    snapshot, own_txid, computed_at = marker
    blob = gzip.compress(json.dumps(payload, separators=(",", ":"), default=str).encode(), compresslevel=5)
    target = _cursor(registry, request_cr)
    if target is None:
        return
    try:
        with target as cr:
            cr.execute(SQL(
                """INSERT INTO ledgerline_report_cache
                       (key, report_id, company_id, company_ids_key, snapshot, own_txid, computed_at,
                        last_hit_at, hit_count, payload, payload_size, definition_version)
                   VALUES (%(key)s, %(report)s, %(company)s, %(companies)s, %(snapshot)s, %(own)s,
                           %(computed_at)s, %(computed_at)s, 0, %(blob)s, %(size)s, %(version)s)
                   ON CONFLICT (key) DO UPDATE SET
                       snapshot = EXCLUDED.snapshot, own_txid = EXCLUDED.own_txid,
                       computed_at = EXCLUDED.computed_at, last_hit_at = EXCLUDED.last_hit_at,
                       payload = EXCLUDED.payload, payload_size = EXCLUDED.payload_size,
                       definition_version = EXCLUDED.definition_version""",
                key=key, report=report_id, company=company_id,
                companies=",".join(map(str, sorted(company_ids))), snapshot=snapshot, own=own_txid,
                computed_at=computed_at.replace(tzinfo=None) if computed_at.tzinfo else computed_at,
                blob=psycopg2.Binary(blob), size=len(blob), version=definition_version,
            ))
    except psycopg2.Error:
        _logger.warning("Ledgerline: could not store a report cache entry", exc_info=True)


def touch(registry, request_cr, entry_id):
    target = _cursor(registry, request_cr)
    if target is None:
        return
    try:
        with target as cr:
            cr.execute(SQL(
                """UPDATE ledgerline_report_cache
                      SET last_hit_at = now() AT TIME ZONE 'UTC', hit_count = hit_count + 1
                    WHERE id = %s""",
                entry_id,
            ))
    except psycopg2.Error:
        _logger.debug("Ledgerline: cache hit counter not updated", exc_info=True)


def cleanup(cr):
    """TTL + per-company quota (LRU on last_hit_at) — cron (BR-CA-04)."""
    cr.execute(SQL(
        "DELETE FROM ledgerline_report_cache WHERE computed_at < (now() AT TIME ZONE 'UTC') - make_interval(hours => %s)",
        TTL_HOURS,
    ))
    cr.execute(SQL(
        """DELETE FROM ledgerline_report_cache WHERE id IN (
               SELECT id FROM (
                   SELECT id,
                          ROW_NUMBER() OVER w AS rn,
                          SUM(payload_size) OVER w AS cumulated
                     FROM ledgerline_report_cache
                   WINDOW w AS (PARTITION BY company_id ORDER BY last_hit_at DESC, id DESC)
               ) ranked
               WHERE rn > %s OR cumulated > %s)""",
        MAX_ENTRIES_PER_COMPANY, MAX_BYTES_PER_COMPANY,
    ))
    cr.execute(SQL(
        """DELETE FROM ledgerline_ledger_change
            WHERE changed_at < (now() AT TIME ZONE 'UTC') - make_interval(hours => %s)""",
        TTL_HOURS + 1,
    ))
