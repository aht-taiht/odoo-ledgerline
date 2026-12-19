# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""The arithmetic of the B09-DN of ``l10n_vn_tt99_reports`` 19.0, read from its source and run on journal items.

The report itself cannot be run here: its handler is built on ``account_reports`` (Enterprise). What is kept is what
it computes (``models/financial_notes_b09dn.py``, ``_get_account_balances`` and ``_dynamic_lines_generator``), bugs
included, so that the figures of the new notes can be set against the ones the old report gives on the same ledger.
"""


def prefix_balances(env, company, date_from=None, date_to=None):
    """``{code prefix of 3 digits or more: debit - credit}`` over the posted items of the period (as the old report)."""
    domain = [("company_id", "=", company.id), ("parent_state", "=", "posted")]
    if date_from:
        domain.append(("date", ">=", date_from))
    if date_to:
        domain.append(("date", "<=", date_to))
    balances = {}
    for aml in env["account.move.line"].search(domain):
        code = aml.account_id.with_company(company).code or ""
        for length in range(3, len(code) + 1):
            balances[code[:length]] = balances.get(code[:length], 0.0) + aml.debit - aml.credit
    return balances


def notes(balances):
    """The figures the old report prints, named after the line they feed."""
    g = balances.get

    def net(code):
        value = g(str(code).ljust(3, "0")[:3], 0)
        return -value if str(code).startswith(("5", "7")) else value

    out = {"cash_111": g("111", 0), "cash_112": g("112", 0)}
    for account in range(151, 159):
        out[f"stock_{account}"] = g(str(account), 0)
    out["stock_total"] = sum(out[f"stock_{account}"] for account in range(151, 159))   # the provision is not in it
    cost = sum(g(code, 0) for code in ("2111", "2112", "2121", "2122", "2131", "2132"))
    depreciation = g("2141", 0) + g("2142", 0) + g("2143", 0)                            # a credit: negative
    out["fixed_assets_net"] = cost - depreciation                                         # ...subtracted: it adds
    out["investment_property_net"] = g("217", 0) - g("2147", 0)
    out["equity_total"] = (
        g("41111", 0) + g("41112", 0) + g("4112", 0) + g("4118", 0) + g("412", 0) + g("413", 0)
        + g("414", 0) + g("418", 0) + g("4211", 0) + g("4212", 0) - g("419", 0))        # credits are negative here
    sales, financial_income, other_income = net("511"), net("515"), net("711")
    net_revenue = sales - abs(net("521"))
    cogs, selling, admin = abs(net("632")), abs(net("641")), abs(net("642"))
    financial_cost, other_cost = abs(net("635")), abs(net("811"))
    income_tax, minimum_tax = abs(g("8211", 0)), abs(g("82112", 0))                      # 8211 includes 82112
    profit_before_tax = (net_revenue - cogs - selling - admin + financial_income - financial_cost
                         + other_income - other_cost)
    out.update({
        "sales": sales, "financial_income": financial_income, "other_income": other_income, "net_revenue": net_revenue,
        "cogs": cogs, "financial_cost": financial_cost, "selling": selling, "admin": admin, "other_cost": other_cost,
        "income_tax": income_tax, "profit_before_tax": profit_before_tax,
        "profit_after_tax": profit_before_tax - income_tax - minimum_tax,                # 8212 is not in it
    })
    return out
