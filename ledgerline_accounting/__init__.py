# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import logging

from odoo.fields import Command

_logger = logging.getLogger(__name__)

FINANCE_MENU_XMLID = "account.menu_finance"
MANAGER_GROUP_XMLID = "account.group_account_manager"
ACCOUNTANT_GROUP_XMLID = "account.group_account_user"

# The menu is relabelled in English and Vietnamese. The Vietnamese text must
# match the translation of "Accounting" in account/i18n/vi.po.
MENU_LABEL = {"en_US": "Accounting", "vi_VN": "Kế toán"}
ORIGINAL_MENU_LABEL = {"en_US": "Invoicing", "vi_VN": "Hóa đơn"}


def _installed_languages(env):
    return {code for code, _name in env["res.lang"].get_installed()} | {"en_US"}


def _set_finance_menu_label(env, labels):
    """Rename the root Accounting menu, keeping one label per installed language."""
    menu = env.ref(FINANCE_MENU_XMLID, raise_if_not_found=False)
    if not menu:
        _logger.warning("Ledgerline: %s not found, menu label left unchanged", FINANCE_MENU_XMLID)
        return
    installed = _installed_languages(env)
    translations = {lang: value for lang, value in labels.items() if lang in installed}
    # The menu belongs to the account module and may be read-only for the
    # current user; the label is part of the bundle configuration.
    menu.sudo().update_field_translations("name", translations)  # sudo: menu of the account module


def _link_manager_to_accountant(env):
    manager = env.ref(MANAGER_GROUP_XMLID, raise_if_not_found=False)
    accountant = env.ref(ACCOUNTANT_GROUP_XMLID, raise_if_not_found=False)
    if not manager or not accountant:
        _logger.warning("Ledgerline: accounting groups not found, implication left unchanged")
        return
    manager = manager.sudo()  # sudo: groups of the account module, set up by the bundle
    if accountant not in manager.implied_ids:
        manager.write({"implied_ids": [Command.link(accountant.id)]})


def _unlink_manager_from_accountant(env):
    manager = env.ref(MANAGER_GROUP_XMLID, raise_if_not_found=False)
    accountant = env.ref(ACCOUNTANT_GROUP_XMLID, raise_if_not_found=False)
    if not manager or not accountant:
        return
    manager = manager.sudo()  # sudo: groups of the account module, set up by the bundle
    if accountant in manager.implied_ids:
        manager.write({"implied_ids": [Command.unlink(accountant.id)]})


def post_init_hook(env):
    """Apply the two bundle-wide changes: group implication and menu label.

    Adding the implication gives existing Accounting administrators the Full
    Accounting rights immediately: Odoo resolves implied groups dynamically.
    """
    _link_manager_to_accountant(env)
    _set_finance_menu_label(env, MENU_LABEL)


def uninstall_hook(env):
    """Undo the bundle-wide changes when the bundle is uninstalled.

    Removing the implication does not delete the groups themselves nor any
    group explicitly assigned to a user. Users who only had Full Accounting
    through the implication lose that effective access; assign the group
    explicitly to users who must keep it (see README).
    """
    _set_finance_menu_label(env, ORIGINAL_MENU_LABEL)
    _unlink_manager_from_accountant(env)
