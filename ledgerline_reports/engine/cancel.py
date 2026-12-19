# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Cancellation of a running computation (BR-OP-05, ADR-T07).

Each computation tags its PostgreSQL session with
``application_name = 'ledgerline:<uid>:<token>'`` and a ``statement_timeout``;
``ledgerline_cancel(token)`` cancels the backend of the *same* user only.
"""
from __future__ import annotations

import re
from contextlib import contextmanager

import psycopg2.errors

from odoo.tools import SQL

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
INTERACTIVE_TIMEOUT_MS = 120_000


class ComputationCancelled(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason  # "user" | "timeout"


def application_name(uid, token):
    return f"ledgerline:{uid}:{token}"


def valid_token(token):
    return bool(token) and bool(TOKEN_RE.match(token))


@contextmanager
def cancellable(env, token, timeout_ms=INTERACTIVE_TIMEOUT_MS):
    """Run the block in a savepoint tagged for cancellation.

    A cancelled or timed-out statement rolls back to the savepoint (the request
    transaction stays usable) and raises :class:`ComputationCancelled`.
    """
    cr = env.cr
    try:
        with cr.savepoint(flush=False):
            cr.execute(SQL("SET LOCAL statement_timeout = %s", int(timeout_ms)))
            if valid_token(token):
                cr.execute(SQL("SET LOCAL application_name = %s", application_name(env.uid, token)))
            yield
    except psycopg2.errors.QueryCanceled as error:
        message = str(error)
        reason = "timeout" if "statement timeout" in message else "user"
        raise ComputationCancelled(reason) from None
    finally:
        # SET LOCAL lasts until the end of the transaction, not of the savepoint
        # release: restore defaults for the rest of the request.
        if not cr.closed:
            try:
                cr.execute(SQL("SET LOCAL statement_timeout TO DEFAULT"))
                cr.execute(SQL("SET LOCAL application_name TO DEFAULT"))
            except psycopg2.Error:
                pass


def cancel(env, token):
    """Cancel the running computation of the current user tagged with ``token``."""
    if not valid_token(token):
        return False
    rows = env.execute_query(SQL(
        """SELECT pg_cancel_backend(pid)
             FROM pg_stat_activity
            WHERE application_name = %s
              AND usename = current_user
              AND pid <> pg_backend_pid()""",
        application_name(env.uid, token),
    ))
    return any(row[0] for row in rows)
