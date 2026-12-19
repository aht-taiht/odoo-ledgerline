# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Shared part of the Vietnam handlers (`05` §2.4, §3.7).

* the custom engines of the definition reports: ``vn_balance`` (balances by account or by partner,
  BR-VN-02/03), ``vn_retained`` (undistributed profit, assumption A-VN-3), ``vn_borrowing_costs``
  (B02 code 24) and ``vn_cash_flow`` (B03 by counterpart account, BR-VN-08);
* the closing-entry filter of the income and cash flow statements (BR-VN-06);
* the statutory PDF document (BR-VN-09, S-19).

One scan of the ledger grouped by account and partner serves every ``vn_balance`` / ``vn_retained``
expression of a report, whatever the number of periods and date scopes.
"""
import logging
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import fields, models
from odoo.addons.ledgerline_reports.engine import dates, formulas
from odoo.fields import Domain
from odoo.tools import SQL, format_date

from . import vn_notation as notation

_logger = logging.getLogger(__name__)

# Cash = 111, 112 (not 1121), 113; cash equivalents = 12811, 12881 (BR-VN-08).
CASH_PREFIXES = ("111", "112", "113", "12811", "12881")
CASH_EXCLUDED = ("1121",)
# Account types of the profit and loss accounts (classes 4 to 8 of the Vietnamese chart of
# accounts). A cash movement whose counterpart is one of them is already part of the profit
# before tax of the indirect method (B03I_01), so it must not be counted a second time in
# "other operating receipts/payments" (B03I_16/17) — otherwise the two methods of the cash
# flow statement would not give the same result (AC-36.2).
PL_ACCOUNT_TYPES = (
    "income", "income_other", "expense", "expense_other", "expense_depreciation", "expense_direct_cost",
)
CLOSING_PREFIX = "911"
RESULT_ACCOUNTS = "S(421,5,6,7,8,911)"  # read by the undistributed profit (420a/420b)
RESULT_PREFIXES = ("5", "6", "7", "8", "911")
# months of an interim statement (option "statement" of B01-DN): 420a / 420b split at its start
INTERIM_MONTHS = {"quarter": 3, "half": 6}
NUMERIC_TYPES = ("monetary", "integer", "float")

# Above this many cash entries in one period, the counterpart query keeps the
# semi-join subquery instead of passing every move id as a literal list.
CASH_MOVE_IN_LIMIT = 25_000


def add_previous_year_group(comp):
    """B02/B03 show the same period of the previous year next to the current one (BR-VN-01).

    The handler adds the second column group itself, so the previous year is there whatever the options.
    """
    if len(comp.column_groups) >= 2:
        return comp.column_groups
    current = comp.column_groups[0]
    date_from, date_to = dates.same_period_last_year(current["date_from"], current["date_to"])
    comp.periods.append((date_from, date_to))
    comp.column_groups.append({
        "key": "p1", "date_from": date_from, "date_to": date_to, "label": comp.period_label(date_from, date_to)})
    return comp.column_groups


def merge_text_columns(result, comp):
    """Show the text columns (code, note) once, in front of the first period, instead of once per period."""
    columns = result["columns"]
    keep = [i for i, col in enumerate(columns) if col["group_key"] == comp.column_groups[0]["key"]
            or col["figure_type"] != "string"]
    if len(keep) == len(columns):
        return result
    new_index = {old: new for new, old in enumerate(keep)}
    result["columns"] = [columns[i] for i in keep]
    for line in result["lines"]:
        line["v"] = [line["v"][i] for i in keep]
        line["audit"] = [line["audit"][i] for i in keep]
        for key in ("fl", "explain", "edit"):
            if line.get(key):
                line[key] = {new_index[i]: value for i, value in line[key].items() if i in new_index}
    return result


class LedgerlineHandlerVnBase(models.AbstractModel):
    _name = "ledgerline.handler.vn.base"
    _inherit = "ledgerline.report.handler"
    _description = "Vietnam Report Handler (shared)"

    # B02 and B03 are computed before the closing entries of the year (BR-VN-06)
    _vn_exclude_closing = False

    # ------------------------------------------------------------------ #
    # Memo of one computation
    # ------------------------------------------------------------------ #
    @staticmethod
    def _vn_state(comp):
        return comp.__dict__.setdefault("_vn_state", {})

    def _vn_codes(self, comp):
        """``{account_id: code}`` of the accounts of the selected companies."""
        return self._vn_account_info(comp)["codes"]

    def _vn_account_info(self, comp):
        """``{"codes": {id: code}, "types": {id: account_type}}`` of the accounts of the selected companies."""
        state = self._vn_state(comp)
        if "accounts" not in state:
            codes = {}
            types = {}
            # Only the codes and the account types are read; the journal items stay filtered
            # by the access rules of the user.
            accounts = self.env["account.account"].sudo().with_context(active_test=False)  # sudo: codes/types only
            for company in comp.companies:
                for account in accounts.with_company(company).search([("company_ids", "in", company.id)]):
                    codes.setdefault(account.id, account.code or "")
                    types.setdefault(account.id, account.account_type)
            state["accounts"] = {"codes": codes, "types": types}
        return state["accounts"]

    def _vn_account_ids(self, comp, prefixes, excluded=()):
        prefixes, excluded = tuple(prefixes), tuple(excluded)
        return {
            account_id for account_id, code in self._vn_codes(comp).items()
            if code.startswith(prefixes) and not (excluded and code.startswith(excluded))
        }

    def _vn_report_terms(self, comp):
        """Terms of every formula of the report, to know which accounts reach a line."""
        state = self._vn_state(comp)
        if "terms" not in state:
            terms = []
            for expr in comp.compiled["expressions"].values():
                if expr["engine"] == "account_codes":
                    for term in formulas.parse_account_codes(expr["formula"]):
                        if term["prefix"]:
                            excluded = tuple(term["excluded"])
                            terms.append(notation.Term("+", "S", [term["prefix"]], excluded))
                elif expr["engine"] == "custom":
                    name, args = notation.parse_call(expr["formula"])
                    if name in ("vn_balance", "vn_cash", "vn_less_indirect_tax"):
                        terms += notation.parse_terms(args) or []
                    elif name == "vn_with_restricted":
                        terms += notation.parse_terms(args.partition(",")[2].strip()) or []
                    elif name == "vn_retained":
                        terms += notation.parse_terms(RESULT_ACCOUNTS) or []
            state["terms"] = terms
        return state["terms"]

    # ------------------------------------------------------------------ #
    # BR-VN-06: leave the closing entries out of B02 and B03
    # ------------------------------------------------------------------ #
    def _ledgerline_extra_domain(self, report, comp):
        if not self._vn_exclude_closing:
            return None
        return self._vn_closing_domain(comp)

    def _vn_closing_domain(self, comp):
        """Domain leaving out the closing entries of the year (the moves that post on 911), ``None`` when there are none."""
        state = self._vn_state(comp)
        if "closing_domain" not in state:
            ids = sorted(self._vn_account_ids(comp, (CLOSING_PREFIX,)))
            closing_moves = []
            if ids:
                # One lookup for the whole computation, through the ORM so pending
                # writes are flushed and the access rules stay applied. Every move posted on 911,
                # whatever its date.
                query = comp.aml_query(Domain("account_id", "in", ids))
                query.groupby = SQL("1")
                closing_moves = [row[0] for row in self.env.execute_query(
                    query.select(SQL.identifier(query.table._alias, "move_id")))]
            state["closing_domain"] = (
                Domain("move_id", "not in", closing_moves) if closing_moves else None)
        return state["closing_domain"]

    # ------------------------------------------------------------------ #
    # Engines
    # ------------------------------------------------------------------ #
    def _ledgerline_custom_engines(self):
        return {
            "vn_balance": self._vn_engine_balance,
            "vn_result": self._vn_engine_result,
            "vn_non_borrowing": self._vn_engine_non_borrowing,
            "vn_cash": self._vn_engine_cash,
            "vn_with_restricted": self._vn_engine_with_restricted,
            "vn_less_indirect_tax": self._vn_engine_less_indirect_tax,
            "vn_retained": self._vn_engine_retained,
            "vn_borrowing_costs": self._vn_engine_borrowing_costs,
            "vn_cash_flow": self._vn_engine_cash_flow,
            "vn_cash_flow_bs": self._vn_engine_cash_flow_bs,
        }

    def _vn_expression_intervals(self, comp, expr):
        """Date intervals an expression of this handler needs from the scan."""
        name, _args = notation.parse_call(expr["formula"])
        out = []
        if name not in ("vn_balance", "vn_result", "vn_non_borrowing", "vn_retained", "vn_cash", "vn_with_restricted",
                        "vn_less_indirect_tax"):
            return out
        for group in comp.column_groups:
            lo, hi = comp.interval(expr["date_scope"], group)
            if name == "vn_retained":
                year_start, split, hi = self._vn_retained_split(comp, expr, group)
                before = split - dates.ONE_DAY
                out += [(None, hi), (None, before), (split, hi)]
                if split > year_start:
                    out.append((year_start, before))
            else:
                out.append((lo, hi))
        return out

    def _vn_scan(self, comp, intervals=(), result=False):
        """Scan of the ledger by account and partner for every interval of the report (one query).

        ``result=True``: the scan the ``vn_result`` engine reads, without the closing entries of the year, for the
        handlers that need the balances with them (balance sheet notes) and the results of the period without them.
        """
        state = self._vn_state(comp)
        key = "scan_result" if result else "scan"
        known = state.setdefault("intervals_result" if result else "intervals", set())
        if key in state and all(iv in known for iv in intervals):
            return state[key]
        if key not in state:
            for expr in comp.compiled["expressions"].values():
                if expr["engine"] == "custom" and (expr["formula"].partition("(")[0].strip() == "vn_result") == result:
                    known.update(self._vn_expression_intervals(comp, expr))
        known.update(intervals)
        rows, segments = comp.account_segments(
            sorted(known, key=repr), groupby=("partner_id",), domain=self._vn_closing_domain(comp) if result else None)
        by_account = defaultdict(dict)
        for (_company, account_id, group_key), segs in rows.items():
            by_account[account_id][group_key[0]] = segs
        state[key] = {"by_account": by_account, "segments": segments, "totals": {}, "partners": {}}
        return state[key]

    @staticmethod
    def _vn_account_totals(scan, account_id, interval):
        """``(balance, debit, credit)`` of an account over an interval."""
        key = (account_id, interval)
        if key not in scan["totals"]:
            seg_range = scan["segments"].segments(interval)
            balance = debit = credit = 0.0
            for segs in scan["by_account"].get(account_id, {}).values():
                for seg in seg_range:
                    vals = segs.get(seg)
                    if vals:
                        balance += vals[0]
                        debit += vals[1]
                        credit += vals[2]
            scan["totals"][key] = (balance, debit, credit)
        return scan["totals"][key]

    @staticmethod
    def _vn_partner_balances(scan, account_id, interval):
        key = (account_id, interval)
        if key not in scan["partners"]:
            seg_range = scan["segments"].segments(interval)
            out = {}
            for partner_id, segs in scan["by_account"].get(account_id, {}).items():
                total = sum(segs[seg][0] for seg in seg_range if seg in segs)
                if total:
                    out[partner_id] = total
            scan["partners"][key] = out
        return scan["partners"][key]

    def _vn_evaluate(self, comp, scan, terms, interval, skip=frozenset()):
        """Value of a list of notation terms over one interval, leaving the accounts ``skip`` out."""
        total = 0.0
        for term in terms:
            account_ids = self._vn_account_ids(comp, term.prefixes, term.excluded) - skip
            if term.kind in ("ND", "CD"):
                # BR-VN-03: balance of each partner over the accounts, then the debit (or credit) partners
                partners = defaultdict(float)
                for account_id in account_ids:
                    for partner_id, balance in self._vn_partner_balances(scan, account_id, interval).items():
                        partners[partner_id] += balance
                value = 0.0
                for balance in partners.values():
                    balance = comp.round(balance)
                    value += max(balance, 0.0) if term.kind == "ND" else max(-balance, 0.0)
            else:
                value = 0.0
                for account_id in account_ids:
                    balance, debit, credit = self._vn_account_totals(scan, account_id, interval)
                    balance = comp.round(balance)
                    value += {
                        "N": max(balance, 0.0), "C": max(-balance, 0.0), "S": balance,
                        "PSN": debit, "PSC": credit,
                    }[term.kind]
            total += term.sign * value
        return comp.round(total)

    def _vn_engine_result(self, comp, expr):
        """Like ``vn_balance``, without the closing entries of the year: the result of the period (notes to B02)."""
        return self._vn_engine_balance(comp, expr, result=True)

    def _vn_engine_balance(self, comp, expr, result=False):
        _name, args = notation.parse_call(expr["formula"])
        terms = notation.parse_terms(args)
        if terms is None:
            _logger.error("Ledgerline VN: invalid formula %s", expr["formula"])
            return {}
        scan = self._vn_scan(comp, result=result)
        return {
            group["key"]: self._vn_evaluate(comp, scan, terms, comp.interval(expr["date_scope"], group))
            for group in comp.column_groups
        }

    def _vn_borrowing_ids(self, comp):
        """Accounts with the borrowing tag of the company: their cash flows are interest paid (04 / 14)."""
        state = self._vn_state(comp)
        if "borrowing" not in state:
            tag = comp.company.ledgerline_vn_borrowing_tag_id
            ids = set()
            if tag:
                accounts = self.env["account.account"].sudo().with_context(active_test=False)  # sudo: tags only
                ids = set(accounts.search([("tag_ids", "in", tag.id), ("id", "in", list(self._vn_codes(comp)))]).ids)
            state["borrowing"] = frozenset(ids)
        return state["borrowing"]

    def _vn_restricted_ids(self, comp, term=None):
        """Cash accounts tagged as restricted (option O2): ``term`` "short" or "long", or both when None."""
        state = self._vn_state(comp)
        key = f"restricted_{term or 'all'}"
        if key not in state:
            company = comp.company
            terms = ("short", "long") if term is None else (term,)
            tags = [company[f"ledgerline_vn_restricted_cash_{t}_tag_id"].id for t in terms if t in ("short", "long")]
            ids = set()
            if any(tags):
                accounts = self.env["account.account"].sudo().with_context(active_test=False)  # sudo: tags only
                ids = set(accounts.search([("tag_ids", "in", [t for t in tags if t]),
                                           ("id", "in", list(self._vn_codes(comp)))]).ids)
            state[key] = frozenset(ids)
        return state[key]

    def _vn_engine_cash(self, comp, expr):
        """``vn_cash(...)``: as ``vn_balance``, without the restricted cash accounts (code 111, option O2)."""
        _name, args = notation.parse_call(expr["formula"])
        terms = notation.parse_terms(args)
        if terms is None:
            _logger.error("Ledgerline VN: invalid formula %s", expr["formula"])
            return {}
        # the intervals are given: B03 reads these lines of B01 through its own computation
        intervals = {group["key"]: comp.interval(expr["date_scope"], group) for group in comp.column_groups}
        scan = self._vn_scan(comp, list(intervals.values()))
        skip = self._vn_restricted_ids(comp)
        return {key: self._vn_evaluate(comp, scan, terms, interval, skip) for key, interval in intervals.items()}

    def _vn_engine_with_restricted(self, comp, expr):
        """``vn_with_restricted(short|long, ...)``: the terms plus the debit balance of the restricted cash accounts
        of that term (codes 165 and 274, option O2)."""
        _name, args = notation.parse_call(expr["formula"])
        term, _sep, rest = args.partition(",")
        terms = notation.parse_terms(rest.strip())
        if terms is None or term.strip() not in ("short", "long"):
            _logger.error("Ledgerline VN: invalid formula %s", expr["formula"])
            return {}
        intervals = {group["key"]: comp.interval(expr["date_scope"], group) for group in comp.column_groups}
        scan = self._vn_scan(comp, list(intervals.values()))
        restricted = self._vn_restricted_ids(comp, term.strip())
        out = {}
        for key, interval in intervals.items():
            value = self._vn_evaluate(comp, scan, terms, interval, restricted)
            for account_id in restricted:
                value += max(comp.round(self._vn_account_totals(scan, account_id, interval)[0]), 0.0)
            out[key] = comp.round(value)
        return out

    def _vn_indirect_taxes(self, comp, intervals):
        """``{interval: amount}`` of the indirect taxes taken out of the sales revenue: debit of 511 (5117 left out)
        in an entry crediting 333 (special consumption, export... collected for the State, Appendix IV of TT99)."""
        revenue = sorted(self._vn_account_ids(comp, ("511",), ("5117",)))
        taxes = sorted(self._vn_account_ids(comp, ("333",)))
        if not (revenue and taxes and intervals):
            return {}
        domain = (Domain("account_id", "in", revenue) & Domain("debit", ">", 0)
                  & Domain("move_id.line_ids", "any", Domain("account_id", "in", taxes) & Domain("credit", ">", 0)))
        rows, segments = comp.account_segments(intervals, domain=domain)
        out = {}
        for interval in intervals:
            seg_range = segments.segments(interval)
            out[interval] = sum(segs[seg][1] for segs in rows.values() for seg in seg_range if seg in segs)
        return out

    def _vn_engine_less_indirect_tax(self, comp, expr):
        """``vn_less_indirect_tax(...)``: as ``vn_balance``, less the indirect taxes taken out of the sales revenue.

        B02-DN: code 01 is the revenue net of them, and code 02 (revenue deductions) does not count them."""
        _name, args = notation.parse_call(expr["formula"])
        terms = notation.parse_terms(args)
        if terms is None:
            _logger.error("Ledgerline VN: invalid formula %s", expr["formula"])
            return {}
        intervals = {group["key"]: comp.interval(expr["date_scope"], group) for group in comp.column_groups}
        scan = self._vn_scan(comp, list(intervals.values()))
        taxes = self._vn_indirect_taxes(comp, sorted(set(intervals.values()), key=repr))
        return {key: comp.round(self._vn_evaluate(comp, scan, terms, interval) - taxes.get(interval, 0.0))
                for key, interval in intervals.items()}

    def _vn_engine_non_borrowing(self, comp, expr):
        """``vn_non_borrowing(...)``: as ``vn_balance``, without the accounts of the borrowing tag (F-06).

        The indirect method counts the interest through 06 (borrowing costs) and 14 (interest paid): the
        accrued or prepaid interest must not be counted again with the payables (11) or prepaid expenses (12).
        """
        _name, args = notation.parse_call(expr["formula"])
        terms = notation.parse_terms(args)
        if terms is None:
            _logger.error("Ledgerline VN: invalid formula %s", expr["formula"])
            return {}
        scan = self._vn_scan(comp)
        skip = self._vn_borrowing_ids(comp)
        return {
            group["key"]: self._vn_evaluate(comp, scan, terms, comp.interval(expr["date_scope"], group), skip)
            for group in comp.column_groups
        }

    def _vn_engine_retained(self, comp, expr):
        """420a / 420b: undistributed profit including the result of the classes 5 to 8 not yet closed (A-VN-3).

        Appendix IV of TT99: on an annual statement 420a is 4211 and 420b is 4212; on an interim statement 420a also
        takes the profit of the year up to the start of the period (4212 and the unclosed results before it) and 420b
        is the profit of the period. The opening column is the statement of the previous year end: split at its year.
        """
        _name, which = notation.parse_call(expr["formula"])
        # 421 itself (a postable parent) is read with the previous years (4211)
        account = notation.parse_terms("S(421~4212)" if which == "prior" else "S(4212)")
        current_year = notation.parse_terms("S(4212)")
        results = notation.parse_terms("S(%s)" % ",".join(RESULT_PREFIXES))
        scan = self._vn_scan(comp)
        out = {}
        for group in comp.column_groups:
            year_start, split, hi = self._vn_retained_split(comp, expr, group)
            before = split - dates.ONE_DAY
            # 4212 moves of this year before the period: part of 420a on an interim statement
            moved = self._vn_evaluate(comp, scan, current_year, (year_start, before)) if split > year_start else 0.0
            if which == "prior":
                value = (self._vn_evaluate(comp, scan, account, (None, hi)) + moved
                         + self._vn_evaluate(comp, scan, results, (None, before)))
            else:
                value = (self._vn_evaluate(comp, scan, account, (None, hi)) - moved
                         + self._vn_evaluate(comp, scan, results, (split, hi)))
            out[group["key"]] = comp.round(-value)
        return out

    @staticmethod
    def _vn_retained_split(comp, expr, group):
        """``(year_start, split, hi)`` of a 420a / 420b column: 420a reads up to ``split``, 420b from it.

        ``split`` is the start of the fiscal year, or of the quarter (half-year) holding the reporting date on an
        interim statement; the opening column is always the previous year end statement."""
        _lo, hi = comp.interval(expr["date_scope"], group)
        year_start = comp.fiscal_year(hi)[0]
        months = INTERIM_MONTHS.get(comp.options.extra_dict().get("statement"), 12)
        if months == 12 or expr["date_scope"] == "to_beginning_of_fiscalyear":
            return year_start, year_start, hi
        elapsed = (hi.year - year_start.year) * 12 + hi.month - year_start.month
        return year_start, year_start + relativedelta(months=elapsed - elapsed % months), hi

    def _vn_engine_borrowing_costs(self, comp, expr):
        tag = comp.company.ledgerline_vn_borrowing_tag_id
        if not tag:
            return {group["key"]: 0.0 for group in comp.column_groups}
        intervals = [comp.interval(expr["date_scope"], group) for group in comp.column_groups]
        # expense accounts only: the tag may also sit on the accrued (335) or prepaid (242) interest accounts
        rows, segments = comp.account_segments(intervals, domain=Domain("account_id.tag_ids", "in", [tag.id])
                                               & Domain("account_id.account_type", "in", PL_ACCOUNT_TYPES))
        out = {}
        for group, interval in zip(comp.column_groups, intervals, strict=True):
            seg_range = segments.segments(interval)
            out[group["key"]] = comp.round(sum(
                segs[seg][0] for segs in rows.values() for seg in seg_range if seg in segs))
        return out

    # ------------------------------------------------------------------ #
    # B03: cash flows by counterpart account
    # ------------------------------------------------------------------ #
    def _vn_cash_rules(self, comp):
        """Mapping rules of the company, most specific first (BR-VN-08)."""
        state = self._vn_state(comp)
        if "rules" not in state:
            rules = self.env["ledgerline.vn.cashflow.map"].search([
                ("company_id", "in", [False, comp.company.id]), ("active", "=", True)])
            state["rules"] = sorted([{
                "prefix": rule.account_prefix,
                "excluded": tuple(p for p in (rule.exclude_prefixes or "").split(",") if p),
                "direction": rule.direction,
                "journal": rule.journal_id.id,
                "tag": rule.account_tag_id.id,
                "code": rule.line_code,
                "order": (0 if rule.company_id else 1, -len(rule.account_prefix),
                          0 if (rule.journal_id or rule.account_tag_id) else 1, rule.sequence, rule.id),
            } for rule in rules], key=lambda r: r["order"])
        return state["rules"]

    def _vn_cash_account_ids(self, comp):
        return self._vn_account_ids(comp, CASH_PREFIXES, CASH_EXCLUDED)

    def _vn_cash_move_ids(self, comp, cash_ids, df, dt):
        """Entries of the period with at least one cash line (one query, memoised per period).

        Reading the ids first lets the counterpart query filter on a plain list of
        move ids: PostgreSQL then keeps a single scan instead of re-evaluating the
        semi-join for every line (the super-linear cost seen on B03).
        """
        state = self._vn_state(comp)
        cache = state.setdefault("cash_move_ids", {})
        key = (df, dt)
        if key not in cache:
            query = comp.aml_query(comp.base_domain(df, dt) & Domain("account_id", "in", cash_ids))
            query.groupby = SQL("1")
            rows = self.env.execute_query(
                query.select(SQL.identifier(query.table._alias, "move_id")))
            cache[key] = [row[0] for row in rows]
        return cache[key]

    def _vn_cash_rows(self, comp, group):
        """Cash movements of one period classified by counterpart: ``{"rows": [(code, account code,
        account id, amount)], "unclassified": amount}``. Transfers between two cash accounts have no
        counterpart and drop out."""
        state = self._vn_state(comp)
        cache = state.setdefault("cash", {})
        if group["key"] in cache:
            return cache[group["key"]]
        cash_ids = sorted(self._vn_cash_account_ids(comp))
        result = {"rows": [], "unclassified": 0.0}
        cache[group["key"]] = result
        if not cash_ids:
            return result
        df, dt = group["date_from"], group["date_to"]
        move_ids = self._vn_cash_move_ids(comp, cash_ids, df, dt)
        if not move_ids:
            return result
        base = comp.base_domain(df, dt) & Domain("account_id", "not in", cash_ids)
        if len(move_ids) <= CASH_MOVE_IN_LIMIT:
            query = comp.aml_query(base & Domain("move_id", "in", move_ids))
        else:
            # Very large period: keep one semi-join rather than sending every id back.
            query = comp.aml_query(base)
            cash_moves = comp.aml_query(comp.base_domain(df, dt) & Domain("account_id", "in", cash_ids))
            query.add_where(SQL("%s IN %s", SQL.identifier(query.table._alias, "move_id"),
                                cash_moves.subselect(SQL.identifier(cash_moves.table._alias, "move_id"))))
        query.groupby = SQL("1, 2, 3")
        alias = query.table._alias
        balance = SQL.identifier(alias, "balance")
        rows = self.env.execute_query(query.select(
            SQL.identifier(alias, "account_id"), SQL.identifier(alias, "journal_id"),
            SQL("%s < 0", balance), SQL("-SUM(%s)", balance)))
        codes = self._vn_codes(comp)
        rules = self._vn_cash_rules(comp)
        borrowing = self._vn_borrowing_ids(comp)
        tags = {}
        if any(rule["tag"] for rule in rules):
            # The tags are only used to pick a mapping rule.
            for account in self.env["account.account"].sudo().with_context(active_test=False).browse(  # sudo: tags only
                    sorted({row[0] for row in rows})):
                tags[account.id] = set(account.tag_ids.ids)
        for account_id, journal_id, inflow, amount in rows:
            amount = amount or 0.0
            if comp.is_zero(amount):
                continue
            code = codes.get(account_id, "")
            line = "04" if (account_id in borrowing and not inflow) else None
            for rule in rules if line is None else ():
                if (code.startswith(rule["prefix"]) and not (rule["excluded"] and code.startswith(rule["excluded"]))
                        and rule["direction"] in ("both", "in" if inflow else "out")
                        and (not rule["journal"] or rule["journal"] == journal_id)
                        and (not rule["tag"] or rule["tag"] in tags.get(account_id, ()))):
                    line = rule["code"]
                    break
            if line:
                result["rows"].append((line, code, account_id, amount))
            else:
                result["unclassified"] += amount
        return result

    @staticmethod
    def _vn_cash_flow_args(expr):
        """``vn_cash_flow(04)`` -> ``("04", ())``; ``vn_cash_flow(06~131,331)`` -> ``("06", ("131", "331"))``."""
        _name, args = notation.parse_call(expr["formula"])
        line, _sep, excluded = args.partition("~")
        return line.strip(), tuple(p.strip() for p in excluded.split(",") if p.strip())

    def _vn_engine_cash_flow(self, comp, expr):
        """``vn_cash_flow(04)`` or ``vn_cash_flow(06~131,331)``: flows of one code, leaving out counterparts."""
        line, excluded = self._vn_cash_flow_args(expr)
        out = {}
        for group in comp.column_groups:
            data = self._vn_cash_rows(comp, group)
            out[group["key"]] = comp.round(sum(
                amount for code, account_code, _account_id, amount in data["rows"]
                if code == line and not (excluded and account_code.startswith(excluded))))
        return out

    def _vn_engine_cash_flow_bs(self, comp, expr):
        """Same as :meth:`_vn_engine_cash_flow`, but only the counterparts on the balance sheet.

        The indirect method uses it for "other operating receipts/payments" (B03I_16/17): a cash
        movement whose counterpart is a profit and loss account is already in the profit before
        tax (B03I_01), so counting it again would make the indirect method differ from the
        direct one (AC-36.2).
        """
        line, excluded = self._vn_cash_flow_args(expr)
        types = self._vn_account_info(comp)["types"]
        out = {}
        for group in comp.column_groups:
            data = self._vn_cash_rows(comp, group)
            out[group["key"]] = comp.round(sum(
                amount for code, account_code, account_id, amount in data["rows"]
                if code == line
                and not (excluded and account_code.startswith(excluded))
                and types.get(account_id) not in PL_ACCOUNT_TYPES))
        return out

    # ------------------------------------------------------------------ #
    # Statutory print (BR-VN-09, S-19)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _vn_format_number(value, digits=0):
        """``1.234.567``, negative in brackets, zero as a dash (BR-VN-09)."""
        if value is None or value == "":
            return ""
        if not isinstance(value, (int, float)):
            return str(value)
        if abs(value) < 0.5 * 10 ** -digits:
            return "-"
        text = f"{abs(value):,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return f"({text})" if value < 0 else text

    def _vn_statutory_form(self, source):
        """Title, form number and orientation of the report (override per handler)."""
        return

    def _vn_unit_label(self, source):
        _ = self.env._
        return {"u": _("Vietnamese dong"), "k": _("Thousand dong"), "m": _("Million dong")}[source.rounding]

    def _vn_period_label(self, source, form):
        env = self.env
        groups = source.comp.column_groups
        date_to = groups[0]["date_to"]
        date_from = groups[0]["date_from"]
        if form["period"] == "date":
            return env._("As at %(date)s", date=format_date(env, date_to, date_format="long"))
        year_start, year_end = source.comp.fiscal_year(date_to)
        if date_from == year_start and date_to == year_end:
            return env._("Year %(year)s", year=year_end.year)
        return env._("From %(date_from)s to %(date_to)s",
                     date_from=format_date(env, date_from, date_format="long"),
                     date_to=format_date(env, date_to, date_format="long"))

    def _vn_statutory_rows(self, source):
        """Rows of the table: ``(name, depth, bold, cells)`` from the report lines, None when not applicable."""
        return

    def _ledgerline_pdf_document(self, source, rows):
        form = self._vn_statutory_form(source)
        if not form:
            return None
        env = self.env
        company = source.comp.company
        partner = company.partner_id
        address = ", ".join(filter(None, [partner.street, partner.street2, partner.city, partner.state_id.name]))
        columns, table_rows, numbers = self._vn_statutory_table(source, form)
        title = form["title"]
        data = {
            "form": {
                "number": form.get("number") or "",
                "legal": form.get("legal") or "",
                "title": title,
                "subtitle": form.get("subtitle") or "",
                "period": self._vn_period_label(source, form),
                "unit": self._vn_unit_label(source),
                "short_name": form["short_name"],
                "note": form.get("note") or "",
                "landscape": bool(form.get("landscape")),
            },
            "company": {"name": company.name or "", "address": address, "vat": company.vat or ""},
            "columns": columns,
            "group_headers": self._vn_group_headers(columns),
            "numbers": numbers,
            "rows": table_rows,
            "include_draft": source.comp.options.include_draft,
            "signers": [
                (env._("Prepared by"), company.ledgerline_vn_preparer or ""),
                (env._("Chief accountant"), company.ledgerline_vn_chief_accountant or ""),
                (env._("Director"), company.ledgerline_vn_director or ""),
            ],
            "prepared_on": env._("Prepared on %(date)s", date=format_date(
                env, fields.Date.context_today(source.comp.report), date_format="long")),
            "report_date": format_date(env, source.comp.column_groups[0]["date_to"]),
        }
        xmlid = ("l10n_vn_tt99_statements.action_report_vn_statutory_landscape" if form.get("landscape")
                 else "l10n_vn_tt99_statements.action_report_vn_statutory")
        return xmlid, data

    @staticmethod
    def _vn_group_headers(columns):
        """Header cells over the columns: ``[(label, colspan)]`` when the columns belong to groups, else ``[]``."""
        if not any(c.get("group") for c in columns):
            return []
        headers = []
        for column in columns:
            if headers and headers[-1][0] == column.get("group", ""):
                headers[-1][1] += 1
            else:
                headers.append([column.get("group", ""), 1])
        return headers

    def _vn_statutory_table(self, source, form):
        """``(columns, rows, numbers)`` of the statutory table (default: every column of the report)."""
        columns = [{"label": c["label"], "group": "", "numeric": c["figure_type"] in NUMERIC_TYPES}
                   for c in source.columns]
        return columns, self._vn_table_rows(source), [str(i + 1) for i in range(len(columns))]

    def _vn_table_rows(self, source):
        return [{
            "name": r["name"], "depth": r["depth"], "bold": self._vn_row_bold(r),
            "cells": [self._vn_cell(source, v, c) for v, c in zip(r["values"], source.columns, strict=False)],
        } for r in source.iter_rows()]

    @staticmethod
    def _vn_row_bold(row):
        # a voucher under a line carries the group of that line: the line's highlight is not the voucher's
        return row["kind"] in ("total", "group") or (
            row["kind"] not in ("detail", "initial") and (row["group"].get("hl") or 9) <= 3)

    def _vn_two_period_table(self, source, form):
        """B02 / B03: code, note, current year, previous year."""
        _ = self.env._
        groups = source.comp.column_groups
        year_start, year_end = source.comp.fiscal_year(groups[0]["date_to"])
        full_year = groups[0]["date_from"] == year_start and groups[0]["date_to"] == year_end
        headers = [_("Current year"), _("Previous year")] if full_year else [_("Current period"), _("Previous period")]
        money = iter(headers)
        columns = [{"label": next(money) if c["figure_type"] in NUMERIC_TYPES else c["label"], "group": "",
                    "numeric": c["figure_type"] in NUMERIC_TYPES} for c in source.columns]
        return columns, self._vn_table_rows(source), [str(i + 1) for i in range(len(columns))]

    def _vn_cell(self, source, value, column):
        if column["figure_type"] in NUMERIC_TYPES and isinstance(value, (int, float)):
            digits = source.comp.currency.decimal_places if source.rounding == "u" else 0
            return self._vn_format_number(source.scaled(value, column), digits)
        if column["figure_type"] == "date" and value:
            return fields.Date.to_date(value).strftime("%d/%m/%Y")      # day first, as the forms are written
        return "" if value is None else str(value)
