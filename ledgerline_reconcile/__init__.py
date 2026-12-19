# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from . import models
from . import wizard


def uninstall_hook(env):
    """Journals importing with Ledgerline go back to "Undefined Yet" (the selection value disappears)."""
    env["account.journal"].search([("bank_statements_source", "=", "ledgerline_file_import")]).write(
        {"bank_statements_source": "undefined"},
    )
    env.cr.execute("DROP INDEX IF EXISTS account_move_line__ledgerline_open_amount_idx")
