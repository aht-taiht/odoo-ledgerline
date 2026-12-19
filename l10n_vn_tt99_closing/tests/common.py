# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import datetime

from odoo.addons.l10n_vn_tt99_statements.tests.common import M, VnCommon  # noqa: F401
from odoo.tests import Form

D = datetime.date
LOCK_ORDER = ["sale_lock_date", "purchase_lock_date", "tax_lock_date", "fiscalyear_lock_date", "hard_lock_date"]


class ClosingCommon(VnCommon):
    """The Vietnamese ledger of the statements module, seen by the people who close the books."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.create_user("vn_close_manager", "account.group_account_manager,account.group_account_user")
        cls.accountant = cls.create_user("vn_close_accountant", "account.group_account_user")
        cls.readonly = cls.create_user("vn_close_readonly", "account.group_account_readonly")

    def lock_wizard(self, user=None, company=None, lang=None, **new_dates):
        """The lock date wizard of ``ledgerline_closing`` with the given new dates entered."""
        env = self.env(user=user or self.manager)
        if company:
            env = env(context=dict(env.context, allowed_company_ids=[company.id]))
        if lang:
            env = env(context=dict(env.context, lang=lang))
        form = Form(env["ledgerline.lock.date.wizard"])
        for field, day in new_dates.items():
            with form.line_ids.edit(LOCK_ORDER.index(field)) as line:
                line.new_date = day
        return form.save()

    @staticmethod
    def checks(wizard):
        return {(c.lock_field, c.kind): c for c in wizard.check_ids}
