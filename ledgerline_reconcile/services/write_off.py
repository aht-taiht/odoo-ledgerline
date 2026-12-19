# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Journal item values for amounts booked "to an account": write-offs, Post to account,
reconciliation model lines. Shared by the bank workspace and Reconcile Items (BR-BK-03/05/10)."""
import re

from odoo import Command


def lines_with_taxes(env, company, currency, *, account, amount_currency, balance, label,
                     partner=None, taxes=None, analytic_distribution=None, extra_vals=None):
    """Values of the journal items booking ``amount_currency``/``balance`` (signed: debit > 0)
    on ``account``. With taxes, the amount is tax-included and split into a base item and tax
    items by the Community tax engine; the totals are exactly the given amounts."""
    partner = partner or env["res.partner"]
    taxes = taxes or env["account.tax"]
    base_vals = {
        "name": label,
        "account_id": account.id,
        "partner_id": partner.id,
        "currency_id": currency.id,
        "amount_currency": amount_currency,
        "balance": balance,
        "analytic_distribution": analytic_distribution or False,
        **(extra_vals or {}),
    }
    if not taxes or currency.is_zero(amount_currency):
        return [base_vals]

    AccountTax = env["account.tax"]
    sign = 1.0 if amount_currency > 0 else -1.0
    tax_use = taxes[:1].type_tax_use
    # Debit with a purchase tax / credit with a sales tax = normal repartition, otherwise refund.
    is_refund = (tax_use == "purchase" and sign < 0) or (tax_use == "sale" and sign > 0)
    rate = abs(amount_currency / balance) if balance else 1.0
    base_line = AccountTax._prepare_base_line_for_taxes_computation(
        None,
        price_unit=abs(amount_currency),
        quantity=1.0,
        tax_ids=taxes,
        currency_id=currency,
        special_mode="total_included",
        sign=sign,
        is_refund=is_refund,
        rate=rate,
        partner_id=partner,
        account_id=account,
        analytic_distribution=analytic_distribution or None,
    )
    AccountTax._add_tax_details_in_base_lines([base_line], company)
    AccountTax._round_base_lines_tax_details([base_line], company)
    AccountTax._add_accounting_data_in_base_lines_tax_details([base_line], company)
    results = AccountTax._prepare_tax_lines([base_line], company)
    _base, amounts = results["base_lines_to_update"][0]
    base_vals.update({
        "tax_ids": [Command.set(taxes.ids)],
        "tax_tag_ids": amounts["tax_tag_ids"],
        "amount_currency": amounts["amount_currency"],
        "balance": amounts["balance"],
    })
    vals_list = [base_vals]
    for tax_vals in results["tax_lines_to_add"]:
        vals_list.append({
            **tax_vals,
            "name": tax_vals.get("name") or label,
            "currency_id": currency.id,
            **(extra_vals or {}),
        })
    # The tax engine rounds per line: keep the requested total on the base item.
    delta_ac = currency.round(amount_currency - sum(v["amount_currency"] for v in vals_list))
    delta_bal = company.currency_id.round(balance - sum(v["balance"] for v in vals_list))
    base_vals["amount_currency"] = currency.round(base_vals["amount_currency"] + delta_ac)
    base_vals["balance"] = company.currency_id.round(base_vals["balance"] + delta_bal)
    return vals_list


def parse_label_amount(pattern, text):
    """Amount extracted by a "From label" model line (BR-BK-10). Two capture groups mean
    integer part + decimals; one group may contain thousands separators. ``None`` if no match."""
    if not pattern or not text:
        return None
    try:
        match = re.search(pattern, text)
    except re.error:
        return None
    if not match:
        return None
    groups = [g for g in match.groups() if g is not None] or [match.group(0)]
    try:
        if len(groups) >= 2:
            return float(f"{re.sub(r'[^0-9]', '', groups[0])}.{re.sub(r'[^0-9]', '', groups[1])}")
        raw = groups[0].strip()
        if "," in raw and "." in raw:
            raw = raw.replace(",", "") if raw.rfind(".") > raw.rfind(",") else raw.replace(".", "").replace(",", ".")
        elif "," in raw:
            head, _sep, tail = raw.rpartition(",")
            raw = raw.replace(",", "") if len(tail) == 3 else f"{head.replace(',', '')}.{tail}"
        return float(re.sub(r"[^0-9.\-]", "", raw))
    except ValueError:
        return None
