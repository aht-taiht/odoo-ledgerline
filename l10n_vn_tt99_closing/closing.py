# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Accounts of the end-of-period closing (Circular 99/2025/TT-BTC; R5 of the phase 3 plan) and how to read them."""
from odoo.fields import Domain

# Accounts closed straight to 911. Production costs (621, 622, 623, 627, 631) go through 154 / 632 first.
CLOSING_PREFIXES = ("511", "515", "521", "632", "635", "641", "642", "711", "811", "821")
RESULT_CODE = "911"
# 521 is closed to 511, not to 911 (Appendix II of TT99); 5117 is the revenue of investment property, not of sales
DEDUCTION_PREFIX, REVENUE_PREFIX, PROPERTY_REVENUE = "521", "511", "5117"
PROFIT_CODE = "4212"
RESULT_PREFIX = RESULT_CODE


def accounts_by_prefix(env, company, prefixes):
    """The accounts of ``company`` whose code starts with one of ``prefixes``."""
    return env["account.account"].with_company(company).search(
        Domain("company_ids", "in", company.id)
        & Domain.OR([Domain("code", "=like", f"{prefix}%") for prefix in prefixes]))


def account_by_code(env, company, code):
    return env["account.account"].with_company(company).search(
        [("code", "=", code), ("company_ids", "in", company.id)], limit=1)


def period_balances(env, company, accounts, date_from, date_to):
    """``{account: debit - credit}`` of the posted entries of the period (closing entries included), zeros left out."""
    groups = env["account.move.line"]._read_group(
        Domain("company_id", "child_of", company.id) & Domain("parent_state", "=", "posted")
        & Domain("date", ">=", date_from) & Domain("date", "<=", date_to)
        & Domain("account_id", "in", accounts.ids),
        groupby=["account_id"], aggregates=["balance:sum"])
    return {account: balance for account, balance in groups if not company.currency_id.is_zero(balance)}
