# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""One computation of a report for one set of normalised options.

Flow (`05` §3.1.1): column groups -> expression instances (incl. cross_report)
-> date intervals -> segments -> fetch units (one round trip each) -> Python
post-processing (segment sums, D/C, aggregation, rounding) -> lines.
"""
from __future__ import annotations

import ast
import logging
from collections import defaultdict

from odoo.fields import Domain
from odoo.tools import float_round, format_date

from . import dates, formulas, units

_logger = logging.getLogger(__name__)

LEAF_ENGINES = ("domain", "account_codes", "tax_tags", "external", "custom", "reference", "text")
LINE_DISPLAY_TYPES = ("line_section", "line_subsection", "line_note")
INCOME_EXPENSE_GROUPS = ("income", "expense")

# Cell flags (machine codes, translated on the client)
FLAG_NOT_SUPPORTED = "not_supported"
FLAG_CYCLE = "circular_reference"
FLAG_ZERO_DIVISION = "division_by_zero"
FLAG_FORMULA_ERROR = "formula_error"


class Computation:
    """Holds everything about one run; handlers receive it as ``comp``."""

    def __init__(self, report, compiled, options, handler, *, compile_other=None):
        self.env = report.env
        self.report = report
        self.compiled = compiled
        self.options = options
        self.handler = handler
        self.compile_other = compile_other  # callable(report_id) -> compiled
        self.company = self.env.company
        self.companies = self.env["res.company"].browse(options.company_ids)
        self.currency = self.company.currency_id
        self.periodicity = self.company.ledgerline_tax_periodicity or "monthly"
        self.warnings = []
        self.flag_log = []  # (line_id, label, flag, detail) for QA statistics (K5)
        self._fy_cache = {}
        self.periods = options.periods(self.fiscal_year)
        self.column_groups = [
            {
                "key": f"p{idx}",
                "date_from": df,
                "date_to": dt,
                "label": self.period_label(df, dt),
            }
            for idx, (df, dt) in enumerate(self.periods)
        ]

    # ------------------------------------------------------------------ #
    # Helpers available to handlers
    # ------------------------------------------------------------------ #
    def fiscal_year(self, day):
        key = day
        if key not in self._fy_cache:
            res = self.company.compute_fiscalyear_dates(day)
            self._fy_cache[key] = (res["date_from"], res["date_to"])
        return self._fy_cache[key]

    def period_label(self, df, dt):
        if self.options.period_mode == "single":
            return self.env._("As of %(date)s", date=format_date(self.env, dt))
        return f"{format_date(self.env, df)} – {format_date(self.env, dt)}"

    def interval(self, date_scope, group):
        return dates.scope_interval(
            date_scope, group["date_from"], group["date_to"], self.fiscal_year, self.periodicity
        )

    def base_domain(self, date_min=None, date_max=None, with_search=False):
        """Common domain of every engine reading journal items (BR-OP-02)."""
        opts = self.options
        states = ["posted", "draft"] if opts.include_draft else ["posted"]
        domain = (
            Domain("company_id", "in", list(opts.company_ids))
            & Domain("parent_state", "in", states)
            & Domain("display_type", "not in", LINE_DISPLAY_TYPES)
        )
        filters = self.compiled["filters"]
        if opts.journal_ids and filters.get("journals"):
            domain &= Domain("journal_id", "in", list(opts.journal_ids))
        if opts.partner_ids and filters.get("partner"):
            domain &= Domain("partner_id", "in", list(opts.partner_ids))
        if opts.account_type and filters.get("account_type") not in (False, "disabled"):
            types = {
                "receivable": ["asset_receivable"],
                "payable": ["liability_payable"],
                "both": ["asset_receivable", "liability_payable"],
            }.get(opts.account_type)
            if types:
                domain &= Domain("account_id.account_type", "in", types)
        if opts.unreconciled_only and filters.get("unreconciled"):
            domain &= Domain("reconciled", "=", False)
        if self.compiled.get("only_tax_exigible"):
            domain &= self.env["account.move.line"]._get_tax_exigible_domain()
        if date_min:
            domain &= Domain("date", ">=", date_min)
        if date_max:
            domain &= Domain("date", "<=", date_max)
        extra = self.handler._ledgerline_extra_domain(self.report, self)
        if extra:
            domain &= Domain(extra)
        return domain

    def aml_query(self, domain):
        return self.env["account.move.line"]._search(domain)

    def account_segments(self, intervals, groupby=(), domain=None, extra_sql=None, with_company=False):
        """Run :func:`units.account_segment_rows` for ``intervals``; return (rows, segments)."""
        segments = dates.Segments.from_intervals(intervals)
        if not segments.bounds:
            return {}, segments
        base = self.base_domain(segments.date_min, segments.date_max)
        if domain is not None:
            base &= domain
        query = self.aml_query(base)
        if extra_sql is not None:
            query.add_where(extra_sql(query.table))
        return units.account_segment_rows(self.env, query, segments, groupby, with_company), segments

    def round(self, value):
        return self.currency.round(value)

    def is_zero(self, value):
        return self.currency.is_zero(value)

    def add_flag(self, line_id, label, flag, detail=""):
        self.flag_log.append((line_id, label, flag, detail))

    # ------------------------------------------------------------------ #
    # Definition-based evaluation (BR-EN-01..13)
    # ------------------------------------------------------------------ #
    def evaluate_definition(self):
        """Evaluate every expression of the report for every column group.

        :return: ``ExpressionResults``
        """
        return DefinitionEvaluator(self).run()


class ExpressionResults:
    """Values per instance and column group.

    ``values[instance][group_key] = {"total": v, "groups": {groupkey: v}}``;
    ``flags[instance] = {group_key_or_None: [(flag, detail)]}``.
    """

    def __init__(self):
        self.values = defaultdict(dict)
        self.flags = defaultdict(lambda: defaultdict(list))

    def set(self, inst, group_key, total, groups=None):
        self.values[inst][group_key] = {"total": total, "groups": groups or {}}

    def get(self, inst, group_key):
        return self.values.get(inst, {}).get(group_key, {"total": 0.0, "groups": {}})

    def flag(self, inst, group_key, flag, detail=""):
        entries = self.flags[inst][group_key]
        if (flag, detail) not in entries:
            entries.append((flag, detail))


class DefinitionEvaluator:
    """Evaluates ``account.report`` expressions (all engines, all date scopes)."""

    def __init__(self, comp):
        self.comp = comp
        self.env = comp.env
        self.results = ExpressionResults()
        # instance = (report_id, expression_id, forced_date_scope or None)
        self.instances = {}
        self.compiled_by_report = {comp.compiled["id"]: comp.compiled}
        self.integer_rounding = comp.compiled.get("integer_rounding")

    # -------------------------------------------------------------- #
    def compiled_of(self, report_id):
        if report_id not in self.compiled_by_report:
            self.compiled_by_report[report_id] = self.comp.compile_other(report_id)
        return self.compiled_by_report[report_id]

    def expr(self, inst):
        return self.compiled_of(inst[0])["expressions"][inst[1]]

    def line_of(self, inst):
        compiled = self.compiled_of(inst[0])
        expr = compiled["expressions"][inst[1]]
        return compiled["lines"][compiled["line_index"][expr["line_id"]]]

    def effective_scope(self, inst):
        return inst[2] or self.expr(inst)["date_scope"]

    # -------------------------------------------------------------- #
    def run(self):
        compiled = self.comp.compiled
        roots = [(compiled["id"], expr_id, None) for expr_id in compiled["expressions"]]
        self.collect(roots)
        self.compute_leaves()
        for inst in list(self.instances):
            if self.expr(inst)["engine"] == "aggregation":
                for group in self.comp.column_groups:
                    self.aggregate(inst, group, ())
        return self.results

    # -------------------------------------------------------------- #
    # 1. dependency collection (cross_report, force_date_scope)
    # -------------------------------------------------------------- #
    def collect(self, roots):
        stack = list(roots)
        while stack:
            inst = stack.pop()
            if inst in self.instances:
                continue
            try:
                expr = self.expr(inst)
            except Exception:  # noqa: BLE001 - unreadable cross report: flagged below
                continue
            deps = []
            if expr["engine"] == "aggregation":
                try:
                    deps = self.aggregation_dependencies(inst)
                except formulas.FormulaError as error:
                    self.flag_all_groups(inst, FLAG_FORMULA_ERROR, str(error))
                    deps = []
            self.instances[inst] = deps
            stack.extend(dep for dep in deps if dep is not None)

    def aggregation_dependencies(self, inst):
        """Instances referenced by an aggregation instance, in formula order.

        ``None`` entries stand for unknown terms (flagged at evaluation).
        """
        report_id, expr_id, forced = inst
        expr = self.expr(inst)
        sub = formulas.parse_aggregation_subformula(expr["subformula"])
        target_report = report_id
        child_forced = forced
        if sub["kind"] == "cross_report":
            target = sub["report"]
            try:
                target_report = int(target)
            except ValueError:
                record = self.env.ref(target, raise_if_not_found=False)
                target_report = record.id if record and record._name == "account.report" else None
            if not target_report or target_report == report_id:
                raise formulas.FormulaError(f"cross_report target not found: {target}")
            if sub["force_date_scope"]:
                child_forced = forced or expr["date_scope"]
        compiled = self.compiled_of(target_report)
        line = self.line_of(inst)
        deps = []
        if expr["formula"] == "sum_children":
            for child_id in line["children"]:
                child_expr = compiled["line_expr"].get(child_id, {}).get(expr["label"])
                if child_expr:
                    deps.append((target_report, child_expr, child_forced))
            return deps
        for code, label in self.ordered_terms(expr["formula"]):
            line_id = compiled["code_line"].get(code)
            expr_id = compiled["line_expr"].get(line_id, {}).get(label) if line_id else None
            deps.append((target_report, expr_id, child_forced) if expr_id else None)
        if sub["kind"].startswith("if_other_expr"):
            own = self.compiled_of(report_id)
            line_id = own["code_line"].get(sub["code"])
            expr_id = own["line_expr"].get(line_id, {}).get(sub["label"]) if line_id else None
            deps.append((report_id, expr_id, forced) if expr_id else None)
        return deps

    @staticmethod
    def ordered_terms(formula):
        return [value for kind, value in formulas.tokenize(formula) if kind == "term"]

    def flag_all_groups(self, inst, flag, detail=""):
        for group in self.comp.column_groups:
            self.results.flag(inst, group["key"], flag, detail)
        line_id = self.expr(inst)["line_id"] if inst[1] else False
        self.comp.add_flag(line_id, inst[1], flag, detail)

    # -------------------------------------------------------------- #
    # 2. leaves
    # -------------------------------------------------------------- #
    def compute_leaves(self):
        comp = self.comp
        by_engine = defaultdict(list)
        intervals = []
        for inst in self.instances:
            engine = self.expr(inst)["engine"]
            if engine in LEAF_ENGINES:
                by_engine[engine].append(inst)
                if engine in ("domain", "account_codes", "tax_tags"):
                    scope = self.effective_scope(inst)
                    intervals += [comp.interval(scope, g) for g in comp.column_groups]
        self.segments = dates.Segments.from_intervals(intervals)

        for inst in by_engine["text"]:
            for group in comp.column_groups:
                self.results.set(inst, group["key"], self.expr(inst)["formula"])
        self.compute_account_codes_and_pushed_domains(by_engine["account_codes"], by_engine["domain"])
        self.compute_tax_tags(by_engine["tax_tags"])
        self.compute_external(by_engine["external"])
        self.compute_custom(by_engine["custom"])
        for inst in by_engine["reference"]:
            values = comp.handler._ledgerline_reference_value(comp.report, comp, self.expr(inst))
            if values is None:
                self.flag_all_groups(inst, FLAG_NOT_SUPPORTED, "reference engine")
                for group in comp.column_groups:
                    self.results.set(inst, group["key"], None)
            else:
                for group in comp.column_groups:
                    self.results.set(inst, group["key"], values.get(group["key"]))

    def groupby_of(self, inst):
        groupby = self.line_of(inst)["groupby"]
        aml_fields = self.env["account.move.line"]._fields
        for fname in groupby:
            field = aml_fields.get(fname)
            if not field or not field.store or field.type in ("one2many", "many2many"):
                return None
        return groupby

    def rounded(self, value):
        if self.integer_rounding and isinstance(value, (int, float)):
            return float_round(value, precision_digits=0, rounding_method=self.integer_rounding)
        return value

    def store_from_segments(self, inst, per_group_segments, reducer):
        """``per_group_segments``: ``{groupkey: {segment: number}}``."""
        comp = self.comp
        scope = self.effective_scope(inst)
        for group in comp.column_groups:
            seg_range = self.segments.segments(comp.interval(scope, group))
            groups = {}
            for gkey, seg_values in per_group_segments.items():
                groups[gkey] = dates.sum_segments(seg_values, seg_range)
            total, groups = reducer(groups)
            self.results.set(inst, group["key"], self.rounded(total),
                             {k: self.rounded(v) for k, v in groups.items()})

    # account_codes + domains that only touch account fields (ADR-T04)
    def compute_account_codes_and_pushed_domains(self, code_insts, domain_insts):
        pushed = {}
        line_domains = {}
        for inst in domain_insts:
            expr = self.expr(inst)
            sub = formulas.parse_domain_subformula(expr["subformula"])
            if sub is None:
                self.flag_all_groups(inst, FLAG_NOT_SUPPORTED, f"subformula {expr['subformula']}")
                continue
            try:
                domain = Domain(ast.literal_eval(expr["formula"]))
            except Exception as error:  # noqa: BLE001
                self.flag_all_groups(inst, FLAG_FORMULA_ERROR, str(error))
                continue
            account_domain = self.account_only_domain(domain)
            if account_domain is not None and sub != "count_rows":
                pushed[inst] = (account_domain, sub)
            else:
                line_domains[inst] = (domain, sub)

        if code_insts or pushed:
            self.run_account_unit(code_insts, pushed)
        if line_domains:
            self.run_domain_unit(line_domains)

    @staticmethod
    def account_only_domain(domain):
        """Translate a journal-item domain touching only ``account_id[.x]`` into an
        account domain; ``None`` when not possible."""
        ok = True

        def convert(cond):
            nonlocal ok
            path = cond.field_expr
            if path == "account_id" and cond.operator in ("in", "not in", "=", "!="):
                return Domain("id", cond.operator, cond.value)
            if path.startswith("account_id."):
                return Domain(path[len("account_id."):], cond.operator, cond.value)
            ok = False
            return cond

        converted = domain.map_conditions(convert)
        return converted if ok else None

    def run_account_unit(self, code_insts, pushed):
        """One scan per distinct *extra* group-by: the scan is always grouped by
        account, so ``groupby = account_id`` lines share the scan of plain lines."""
        comp = self.comp
        insts_by_scan = defaultdict(list)
        for inst in [*code_insts, *pushed]:
            groupby = self.groupby_of(inst)
            if groupby is None:
                self.flag_all_groups(inst, FLAG_NOT_SUPPORTED, "group by on a non-stored field")
                continue
            scan = tuple(f for f in groupby if f != "account_id")
            insts_by_scan[scan].append((inst, groupby))
        if not insts_by_scan:
            return
        base = comp.base_domain(self.segments.date_min, self.segments.date_max)
        for scan, inst_groupbys in insts_by_scan.items():
            query = comp.aml_query(base)
            rows = units.account_segment_rows(self.env, query, self.segments, scan, with_company=True)
            pairs = {(company_id, account_id) for (company_id, account_id, _k) in rows}
            views = {}

            def view(groupby, rows=rows, scan=scan, views=views):
                """``{(company, account): {line groupkey: {seg: balance}}}`` for a line group-by."""
                if groupby not in views:
                    by_account = defaultdict(lambda: defaultdict(dict))
                    for (company_id, account_id, extra), segs in rows.items():
                        gkey = tuple(account_id if f == "account_id" else extra[scan.index(f)] for f in groupby)
                        target = by_account[(company_id, account_id)][gkey]
                        for seg, vals in segs.items():
                            target[seg] = target.get(seg, 0.0) + vals[0]
                    views[groupby] = by_account
                return views[groupby]

            insts = [inst for inst, _g in inst_groupbys]
            groupby_of_inst = dict(inst_groupbys)
            codes = self.account_codes(pairs)
            for inst in insts:
                by_account = view(groupby_of_inst[inst])
                if inst in pushed:
                    account_domain, sub = pushed[inst]
                    allowed = self.accounts_matching_domain(account_domain, {p[1] for p in by_account})
                    selected = [(pair, 1, "") for pair in by_account if pair[1] in allowed]
                    reducer = self.domain_reducer(sub)
                else:
                    try:
                        terms = formulas.parse_account_codes(self.expr(inst)["formula"])
                    except formulas.FormulaError as error:
                        self.flag_all_groups(inst, FLAG_FORMULA_ERROR, str(error))
                        continue
                    selected = []
                    for term in terms:
                        if term["tag"]:
                            tagged = self.accounts_with_tag(term["tag"])
                            matches = [p for p in by_account if p[1] in tagged]
                        else:
                            matches = [p for p in by_account if formulas.code_matches(codes.get(p), term)]
                        selected += [(p, term["sign"], term["character"]) for p in matches]
                    reducer = None
                self.store_account_terms(inst, by_account, selected, reducer)

    def store_account_terms(self, inst, by_account, selected, reducer):
        """Sum selected accounts per group key and period, applying D/C per account."""
        comp = self.comp
        scope = self.effective_scope(inst)
        for group in comp.column_groups:
            seg_range = self.segments.segments(comp.interval(scope, group))
            groups = defaultdict(float)
            for pair, sign, character in selected:
                for gkey, segs in by_account[pair].items():
                    amount = dates.sum_segments(segs, seg_range)
                    if character == "D" and amount <= 0:
                        continue
                    if character == "C" and amount >= 0:
                        continue
                    groups[gkey] += sign * amount
            # D/C on a grouped line is evaluated per group key; the total of a
            # D/C expression is evaluated per account over all group keys.
            total = 0.0
            if any(ch for _p, _s, ch in selected):
                for pair, sign, character in selected:
                    amount = sum(dates.sum_segments(segs, seg_range) for segs in by_account[pair].values())
                    if (character == "D" and amount <= 0) or (character == "C" and amount >= 0):
                        continue
                    total += sign * amount
            else:
                total = sum(groups.values())
            if reducer:
                total, groups = reducer(dict(groups), total)
            self.results.set(inst, group["key"], self.rounded(total),
                             {k: self.rounded(v) for k, v in groups.items()})

    @staticmethod
    def domain_reducer(sub):
        def reduce(groups, total):
            if sub == "-sum":
                return -total, {k: -v for k, v in groups.items()}
            if sub == "sum_if_pos":
                return (total if total > 0 else 0.0), {k: (v if v > 0 else 0.0) for k, v in groups.items()}
            if sub == "sum_if_neg":
                return (total if total < 0 else 0.0), {k: (v if v < 0 else 0.0) for k, v in groups.items()}
            return total, groups
        return reduce

    def account_codes(self, pairs):
        """Code of each (company, account) pair — codes are company dependent."""
        accounts_by_company = defaultdict(set)
        for company_id, account_id in pairs:
            accounts_by_company[company_id].add(account_id)
        codes = {}
        Account = self.env["account.account"].sudo()  # sudo: codes only, accounts already filtered by access rules
        for company_id, account_ids in accounts_by_company.items():
            company = self.env["res.company"].browse(company_id) if company_id else self.comp.company
            for account in Account.with_company(company).browse(account_ids):
                codes[(company_id, account.id)] = account.code or ""
        return codes

    def accounts_matching_domain(self, account_domain, candidates=()):
        """Accounts (among ``candidates``) satisfying a domain on account fields.

        Evaluated in memory on the accounts present in the scan (one batched read)
        instead of one SQL query per report line.
        """
        cache = self.__dict__.setdefault("_account_domain_cache", {})
        key = (repr(account_domain), tuple(sorted(candidates)))
        if key not in cache:
            Account = self.env["account.account"].with_context(active_test=False).with_company(self.comp.company)
            records = Account.browse(sorted(candidates))
            try:
                cache[key] = set(records.filtered_domain(account_domain).ids)
            except Exception:  # noqa: BLE001 - domain not evaluable in memory: ask the database
                cache[key] = set(Account._search(account_domain).get_result_ids())
        return cache[key]

    def accounts_with_tag(self, ref):
        cache = self.__dict__.setdefault("_account_tag_cache", {})
        if ref not in cache:
            try:
                tag_id = int(ref)
            except ValueError:
                tag = self.env.ref(ref, raise_if_not_found=False)
                tag_id = tag.id if tag else 0
            Account = self.env["account.account"].with_context(active_test=False)
            cache[ref] = set(Account.search([("tag_ids", "in", [tag_id])]).ids) if tag_id else set()
        return cache[ref]

    def run_domain_unit(self, line_domains):
        comp = self.comp
        base = comp.base_domain(self.segments.date_min, self.segments.date_max)
        by_groupby = defaultdict(dict)
        for inst, (domain, sub) in line_domains.items():
            groupby = self.groupby_of(inst)
            if groupby is None:
                self.flag_all_groups(inst, FLAG_NOT_SUPPORTED, "group by on a non-stored field")
                continue
            by_groupby[groupby][inst] = (domain, sub)
        for groupby, entries in by_groupby.items():
            queries = {}
            keys = {}
            for idx, (inst, (domain, _sub)) in enumerate(entries.items()):
                try:
                    queries[idx] = comp.aml_query(base & domain)
                except Exception as error:  # noqa: BLE001 - invalid stored domain
                    self.flag_all_groups(inst, FLAG_FORMULA_ERROR, str(error))
                    continue
                keys[idx] = inst
            rows = units.domain_rows(self.env, queries, self.segments, groupby)
            for idx, inst in keys.items():
                sub = entries[inst][1]
                data = rows.get(idx, {})
                position = 1 if sub == "count_rows" else 0
                per_group = {gkey: {seg: vals[position] for seg, vals in segs.items()} for gkey, segs in data.items()}
                reducer = self.domain_reducer(sub)
                self.store_from_segments(inst, per_group, lambda groups, r=reducer: r(groups, sum(groups.values())))

    def compute_tax_tags(self, insts):
        if not insts:
            return
        comp = self.comp
        names = {}
        for inst in insts:
            formula = " ".join(self.expr(inst)["formula"].split())
            names[inst] = (formula.startswith("-"), formula.lstrip("-"))
        countries = {self.compiled_of(inst[0])["country_id"] for inst in insts}
        Tag = self.env["account.account.tag"].with_context(active_test=False, lang="en_US")
        tags = Tag.search([
            ("applicability", "=", "taxes"),
            ("name", "in", list({n for _neg, n in names.values()})),
            ("country_id", "in", [c for c in countries if c] or [False]),
        ])
        tag_ids_by_name = defaultdict(set)
        for tag in tags:
            tag_ids_by_name[(tag.country_id.id or False, tag.name)].add(tag.id)
        by_groupby = defaultdict(list)
        for inst in insts:
            groupby = self.groupby_of(inst)
            if groupby is None:
                self.flag_all_groups(inst, FLAG_NOT_SUPPORTED, "group by on a non-stored field")
                continue
            by_groupby[groupby].append(inst)
        base = comp.base_domain(self.segments.date_min, self.segments.date_max)
        for groupby, group_insts in by_groupby.items():
            wanted = set()
            for inst in group_insts:
                wanted |= tag_ids_by_name[(self.compiled_of(inst[0])["country_id"], names[inst][1])]
            rows = units.tax_tag_rows(self.env, comp.aml_query(base), self.segments, wanted, groupby)
            for inst in group_insts:
                negate, name = names[inst]
                per_group = defaultdict(lambda: defaultdict(float))
                for tag_id in tag_ids_by_name[(self.compiled_of(inst[0])["country_id"], name)]:
                    for gkey, segs in rows.get(tag_id, {}).items():
                        for seg, balance in segs.items():
                            per_group[gkey][seg] += balance
                sign = -1 if negate else 1
                self.store_from_segments(
                    inst, per_group,
                    lambda groups, s=sign: (s * sum(groups.values()), {k: s * v for k, v in groups.items()}),
                )

    def compute_external(self, insts):
        if not insts:
            return
        comp = self.comp
        parsed = {}
        for inst in insts:
            expr = self.expr(inst)
            mode, opts = formulas.parse_external(expr["formula"], expr["subformula"])
            if mode is None:
                self.flag_all_groups(inst, FLAG_NOT_SUPPORTED, f"external formula {expr['formula']} {expr['subformula']}")
                for group in comp.column_groups:
                    self.results.set(inst, group["key"], None)
                continue
            parsed[inst] = (mode, opts)
        if not parsed:
            return
        date_max = max(g["date_to"] for g in comp.column_groups)
        records = self.env["account.report.external.value"].search_read(
            [
                ("target_report_expression_id", "in", list({inst[1] for inst in parsed})),
                ("company_id", "in", list(comp.options.company_ids)),
                ("date", "<=", date_max),
            ],
            ["target_report_expression_id", "date", "value", "text_value", "company_id"],
            order="date, id",
        )
        by_expr = defaultdict(list)
        for rec in records:
            by_expr[rec["target_report_expression_id"][0]].append(rec)
        for inst, (mode, opts) in parsed.items():
            expr = self.expr(inst)
            is_text = expr["figure_type"] == "string"
            scope = self.effective_scope(inst)
            for group in comp.column_groups:
                lo, hi = comp.interval(scope, group)
                in_range = [r for r in by_expr[inst[1]] if (lo is None or r["date"] >= lo) and r["date"] <= hi]
                if mode == "sum":
                    value = sum(r["value"] for r in in_range) if not is_text else (in_range[-1]["text_value"] if in_range else "")
                else:
                    latest = {}
                    for rec in in_range:  # ordered by date: keep last per company
                        latest[rec["company_id"][0]] = rec
                    if is_text:
                        value = next(iter(latest.values()))["text_value"] if latest else ""
                    else:
                        value = sum(r["value"] for r in latest.values())
                if not is_text:
                    if opts["rounding"] is not None:
                        value = float_round(value, precision_digits=opts["rounding"])
                    if opts["condition"]:
                        value = self.apply_condition(inst, group, value, opts["condition"])
                    value = self.rounded(value)
                self.results.set(inst, group["key"], value)

    def compute_custom(self, insts):
        if not insts:
            return
        comp = self.comp
        engines = comp.handler._ledgerline_custom_engines() or {}
        for inst in insts:
            expr = self.expr(inst)
            if inst[2] and inst[2] != expr["date_scope"]:
                # a date scope forced by the referring report (cross_report, force_date_scope): the handler reads
                # ``date_scope`` from the expression, so hand it the forced one
                expr = dict(expr, date_scope=inst[2])
            name = expr["formula"].split("(", 1)[0].strip()
            method = engines.get(name)
            if not method:
                self.flag_all_groups(inst, FLAG_NOT_SUPPORTED, f"custom engine {name}")
                for group in comp.column_groups:
                    self.results.set(inst, group["key"], None)
                continue
            values = method(comp, expr) or {}
            for group in comp.column_groups:
                entry = values.get(group["key"], 0.0)
                if isinstance(entry, dict):
                    self.results.set(inst, group["key"], entry.get("total", 0.0), entry.get("groups"))
                else:
                    self.results.set(inst, group["key"], self.rounded(entry))

    # -------------------------------------------------------------- #
    # 3. aggregation
    # -------------------------------------------------------------- #
    def threshold(self, currency_code, amount, group):
        cache = self.__dict__.setdefault("_currency_cache", {})
        if currency_code not in cache:
            cache[currency_code] = self.env["res.currency"].with_context(active_test=False).search(
                [("name", "=", currency_code)], limit=1)
        currency = cache[currency_code]
        if not currency:
            return None
        company = self.comp.company
        if currency == company.currency_id:
            return amount
        return currency._convert(amount, company.currency_id, company, group["date_to"], round=False)

    def apply_condition(self, inst, group, value, sub, other_value=None):
        kind = sub["kind"]
        limit = self.threshold(sub["currency"], sub["amount"], group)
        if limit is None:
            self.results.flag(inst, group["key"], FLAG_NOT_SUPPORTED, f"currency {sub['currency']}")
            return value
        if kind == "if_above":
            return value if value > limit else 0.0
        if kind == "if_below":
            return value if value < limit else 0.0
        if kind == "if_between":
            upper = self.threshold(sub["currency_b"], sub["amount_b"], group)
            if upper is None:
                self.results.flag(inst, group["key"], FLAG_NOT_SUPPORTED, f"currency {sub['currency_b']}")
                return value
            return value if limit < value < upper else 0.0
        if kind == "if_other_expr_above":
            return value if (other_value or 0.0) > limit else 0.0
        if kind == "if_other_expr_below":
            return value if (other_value or 0.0) < limit else 0.0
        return value

    def aggregate(self, inst, group, stack):
        """Evaluate an aggregation instance for one column group (memoised)."""
        gkey = group["key"]
        if gkey in self.results.values.get(inst, {}):
            return self.results.values[inst][gkey]
        if inst in stack:
            cycle = stack[stack.index(inst):]
            for member in cycle:
                self.results.flag(member, gkey, FLAG_CYCLE)
                self.results.set(member, gkey, None)
            self.comp.add_flag(self.expr(inst)["line_id"], self.expr(inst)["label"], FLAG_CYCLE)
            return self.results.values[inst][gkey]
        stack = (*stack, inst)
        expr = self.expr(inst)
        sub = formulas.parse_aggregation_subformula(expr["subformula"])
        deps = self.instances.get(inst, [])
        if sub["kind"] == "unsupported":
            self.results.flag(inst, gkey, FLAG_NOT_SUPPORTED, f"subformula {sub['raw']}")
        dep_values = {}
        for dep in deps:
            if dep is None:
                continue
            if self.expr(dep)["engine"] == "aggregation":
                dep_values[dep] = self.aggregate(dep, group, stack)
            else:
                dep_values[dep] = self.results.get(dep, gkey)
            if self.results.flags.get(dep, {}).get(gkey):
                for flag, detail in self.results.flags[dep][gkey]:
                    if flag in (FLAG_CYCLE, FLAG_NOT_SUPPORTED, FLAG_FORMULA_ERROR):
                        self.results.flag(inst, gkey, flag, detail)

        if inst in self.results.values and gkey in self.results.values[inst]:
            return self.results.values[inst][gkey]  # set by a cycle detection deeper in the stack

        if expr["formula"] == "sum_children":
            total = sum((v["total"] or 0.0) for v in dep_values.values() if isinstance(v["total"], (int, float)))
            groups = defaultdict(float)
            for value in dep_values.values():
                for k, v in value["groups"].items():
                    groups[k] += v or 0.0
            self.finish_aggregate(inst, group, sub, total, dict(groups), dep_values)
            return self.results.values[inst][gkey]

        try:
            tokens = formulas.tokenize(expr["formula"])
        except formulas.FormulaError as error:
            self.results.flag(inst, gkey, FLAG_FORMULA_ERROR, str(error))
            self.results.set(inst, gkey, None)
            return self.results.values[inst][gkey]

        term_deps = deps[: len([t for t in tokens if t[0] == "term"])]
        term_map = {}
        missing = False
        for (_kind, term), dep in zip([t for t in tokens if t[0] == "term"], term_deps):
            term_map[term] = dep
            if dep is None:
                missing = True
        if missing:
            self.results.flag(inst, gkey, FLAG_FORMULA_ERROR, "unknown line code")

        def resolver(group_key=None):
            def resolve(term):
                dep = term_map.get(term)
                if dep is None:
                    return 0.0
                value = dep_values[dep]
                if group_key is not None and self.expr(dep)["line_id"] == expr["line_id"]:
                    raw = value["groups"].get(group_key, 0.0)
                else:
                    raw = value["total"]
                return raw if isinstance(raw, (int, float)) else 0.0
            return resolve

        ignore_zero = sub["kind"] == "ignore_zero_division"
        try:
            total = formulas.evaluate(tokens, resolver())
        except formulas.ZeroDivision:
            total = 0.0
            if not ignore_zero:
                self.results.flag(inst, gkey, FLAG_ZERO_DIVISION)
        except formulas.FormulaError as error:
            total = None
            self.results.flag(inst, gkey, FLAG_FORMULA_ERROR, str(error))

        groups = {}
        same_line_keys = set()
        for dep in term_map.values():
            if dep is not None and self.expr(dep)["line_id"] == expr["line_id"]:
                same_line_keys |= set(dep_values[dep]["groups"])
        for key in same_line_keys:
            try:
                groups[key] = formulas.evaluate(tokens, resolver(key))
            except formulas.ZeroDivision:
                groups[key] = 0.0
            except formulas.FormulaError:
                groups[key] = None
        self.finish_aggregate(inst, group, sub, total, groups, dep_values)
        return self.results.values[inst][gkey]

    def finish_aggregate(self, inst, group, sub, total, groups, dep_values):
        kind = sub["kind"]
        if total is not None:
            if kind in ("if_above", "if_below", "if_between"):
                total = self.apply_condition(inst, group, total, sub)
                groups = {k: self.apply_condition(inst, group, v, sub) for k, v in groups.items() if v is not None}
            elif kind.startswith("if_other_expr"):
                other = [v for d, v in dep_values.items() if d[1] == self.other_expr_id(inst, sub)]
                other_total = other[0]["total"] if other else 0.0
                total = self.apply_condition(inst, group, total, sub, other_total)
            elif kind == "round":
                method = sub["method"]
                precision = 10 ** -sub["digits"]
                total = float_round(total, precision_rounding=precision, rounding_method=method)
                groups = {k: float_round(v, precision_rounding=precision, rounding_method=method)
                          for k, v in groups.items() if v is not None}
            total = self.rounded(total)
            groups = {k: self.rounded(v) for k, v in groups.items() if v is not None}
        self.results.set(inst, group["key"], total, groups)

    def other_expr_id(self, inst, sub):
        compiled = self.compiled_of(inst[0])
        line_id = compiled["code_line"].get(sub["code"])
        return compiled["line_expr"].get(line_id, {}).get(sub["label"]) if line_id else None
