# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import ast
import dataclasses
import logging
import time

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain
from odoo.tools import SQL, float_round

from ..engine import cache, cancel, compiler, dates, export, formulas, paging
from ..engine.computation import Computation
from ..engine.options import (
    MAX_COMPARISON,
    ReportOptions,
    to_bool,
    to_date,
    to_int_tuple,
)
from ..engine.search import clean_needle

_logger = logging.getLogger(__name__)

DEFAULT_HANDLER = "ledgerline.report.handler"


class AccountReport(models.Model):
    _inherit = "account.report"

    ledgerline_handler = fields.Char(
        string="Ledgerline handler",
        help="Technical name of the handler model computing this report in Ledgerline "
             "(empty: the root report's handler, then the generic engine).",
    )

    # ------------------------------------------------------------------ #
    # Definition: handler, version, compiled form
    # ------------------------------------------------------------------ #
    def _ledgerline_get_handler(self):
        self.ensure_one()
        name = self.ledgerline_handler or self.root_report_id.ledgerline_handler or DEFAULT_HANDLER
        if name not in self.env:
            _logger.warning("Ledgerline: handler %s of report %s is not installed", name, self.id)
            name = DEFAULT_HANDLER
        return self.env[name]

    @api.model
    def _ledgerline_definition_versions(self, report_ids):
        """Fingerprint of the definition of each report (lines, expressions,
        columns). ``ctid`` changes on every update, even inside one transaction."""
        if not report_ids:
            return {}
        rows = self.env.execute_query(SQL(
            """SELECT report_id, md5(string_agg(part, ',' ORDER BY part))
                 FROM (
                     SELECT r.id AS report_id, 'r' || r.id || r.write_date::text || r.ctid::text AS part
                       FROM account_report r WHERE r.id = ANY(%(ids)s)
                     UNION ALL
                     SELECT l.report_id, 'l' || l.id || l.write_date::text || l.ctid::text
                       FROM account_report_line l WHERE l.report_id = ANY(%(ids)s)
                     UNION ALL
                     SELECT l.report_id, 'e' || e.id || e.write_date::text || e.ctid::text
                       FROM account_report_expression e
                       JOIN account_report_line l ON l.id = e.report_line_id
                      WHERE l.report_id = ANY(%(ids)s)
                     UNION ALL
                     SELECT c.report_id, 'c' || c.id || c.write_date::text || c.ctid::text
                       FROM account_report_column c WHERE c.report_id = ANY(%(ids)s)
                 ) parts
                GROUP BY report_id""",
            ids=list(report_ids),
        ))
        return dict(rows)

    @api.ormcache("report_id", "version", "lang")
    def _ledgerline_compile_cached(self, report_id, version, lang):
        # The report definitions are configuration data readable by every report user;
        # compiling with sudo makes the shared cache user-independent.
        report = self.sudo().with_context(lang=lang).browse(report_id)  # sudo: shared cache
        return compiler.compile_report(report)

    def _ledgerline_compiled(self, version=None):
        self.ensure_one()
        if version is None:
            version = self._ledgerline_definition_versions([self.id]).get(self.id, "")
        return self._ledgerline_compile_cached(self.id, version, self.env.lang or "en_US")

    def _ledgerline_cross_report_ids(self, compiled):
        ids = set()
        for expr in compiled["expressions"].values():
            if expr["engine"] == "aggregation" and expr["subformula"].startswith("cross_report"):
                sub = formulas.parse_aggregation_subformula(expr["subformula"])
                if sub["kind"] != "cross_report":
                    continue
                try:
                    ids.add(int(sub["report"]))
                except ValueError:
                    record = self.env.ref(sub["report"], raise_if_not_found=False)
                    if record and record._name == "account.report":
                        ids.add(record.id)
        return ids

    # ------------------------------------------------------------------ #
    # Availability, variants, sections (BR-RE-02, BR-RE-03)
    # ------------------------------------------------------------------ #
    def _ledgerline_is_available(self, company):
        self.ensure_one()
        condition = self.availability_condition or "always"
        if condition == "country":
            return self.country_id == company.account_fiscal_country_id
        if condition == "coa":
            return self.chart_template == company.chart_template
        return True

    def _ledgerline_variants(self, company):
        self.ensure_one()
        root = self.root_report_id or self
        if not root.variant_report_ids:
            # common case (no variant): no need to evaluate the company-dependent "active"
            return root if root._ledgerline_is_available(company) else root.browse()
        candidates = (root + root.variant_report_ids).filtered(lambda r: r.active)
        return candidates.filtered(lambda r: r._ledgerline_is_available(company))

    # ------------------------------------------------------------------ #
    # Options (BR-OP-01..08)
    # ------------------------------------------------------------------ #
    def _ledgerline_normalize_options(self, raw):
        """Return ``(ReportOptions, ignored, report, compiled, meta)``.

        ``self`` is the report opened by the menu/URL; the computed report may be
        one of its variants or sections.
        """
        self.ensure_one()
        raw = raw if isinstance(raw, dict) else {}
        ignored = []
        company = self.env.company
        warnings = []

        # Variant and section --------------------------------------------
        variants = self._ledgerline_variants(company)
        report = self
        wanted_variant = to_int_tuple([raw.get("variant_id")])
        if wanted_variant and wanted_variant[0] in variants.ids:
            report = variants.browse(wanted_variant[0])
        elif wanted_variant and wanted_variant[0] != self.id:
            ignored.append("variant")
        if not wanted_variant and variants:
            # BR-TX-03: open the country variant of the company by default
            national = variants.filtered(lambda r: r.country_id and r.country_id == company.account_fiscal_country_id)
            if national and report.country_id != company.account_fiscal_country_id:
                report = national[0]
        if report not in variants and variants:
            report = variants[0]
        if not variants:
            warnings.append({"type": "not_available", "message": self.env._(
                "This report is not available for %(company)s (country or chart of accounts).",
                company=company.name)})
        sections = report.section_report_ids
        main_report = report
        if sections:
            wanted_section = to_int_tuple([raw.get("section_id")])
            report = sections.browse(wanted_section[0]) if wanted_section and wanted_section[0] in sections.ids else sections[0]

        versions = self._ledgerline_definition_versions([report.id])
        compiled = report._ledgerline_compiled(versions.get(report.id, ""))
        filters = compiled["filters"]
        handler = report._ledgerline_get_handler()

        # Companies (BR-MC-01/02) ----------------------------------------
        companies = self.env.companies
        if len(companies.currency_id) > 1:
            warnings.append({"type": "currencies", "message": self.env._(
                "Selected companies use different currencies. Currency translation will be available "
                "in a later version. Showing %(company)s only.", company=company.name)})
            companies = company
        company_ids = tuple(sorted(companies.ids))

        # Period -----------------------------------------------------------
        def fiscal_year(day):
            res = company.compute_fiscalyear_dates(day)
            return res["date_from"], res["date_to"]

        single = not filters.get("date_range")
        period = raw.get("period") if isinstance(raw.get("period"), dict) else {}
        preset = period.get("preset") or compiled["default_opening_date_filter"] or "this_month"
        if preset not in dates.PERIOD_PRESETS:
            ignored.append("period")
            preset = compiled["default_opening_date_filter"] or "this_month"
        today = fields.Date.context_today(self)
        periodicity = company.ledgerline_tax_periodicity or "monthly"
        date_from = date_to = None
        if preset == "custom":
            date_to = to_date(period.get("date_to"))
            date_from = to_date(period.get("date_from"))
            if not date_to or (not single and (not date_from or date_from > date_to)):
                ignored.append("period")
                preset = compiled["default_opening_date_filter"] or "this_month"
                date_from = date_to = None
        if date_to is None:
            date_from, date_to = dates.preset_period(preset, today, fiscal_year, periodicity)
            if single and preset == "today":
                date_to = today
        if single:
            date_from = fiscal_year(date_to)[0]

        # Comparison -------------------------------------------------------
        comparison = raw.get("comparison") if isinstance(raw.get("comparison"), dict) else {}
        if not comparison:
            default_mode, default_count = handler._ledgerline_default_comparison(report) or ("none", 0)
            comparison = {"mode": default_mode, "count": default_count}
        cmp_mode = comparison.get("mode") or "none"
        cmp_count = comparison.get("count") or 1
        if cmp_mode not in dates.COMPARISON_MODES:
            ignored.append("comparison")
            cmp_mode = "none"
        if cmp_mode != "none" and (not filters.get("period_comparison") or handler._ledgerline_ignores_comparison()):
            ignored.append("comparison")
            cmp_mode = "none"
        try:
            cmp_count = max(1, min(MAX_COMPARISON, int(cmp_count)))
        except (TypeError, ValueError):
            cmp_count = 1
        if cmp_mode == "none":
            cmp_count = 0

        # Filters --------------------------------------------------------------
        def gated(key, enabled, value, default):
            if not enabled:
                if value not in (None, default, (), [], "", False):
                    ignored.append(key)
                return default
            return value if value is not None else default

        journal_ids = gated("journals", filters.get("journals"), to_int_tuple(raw.get("journal_ids")), ())
        partner_ids = gated("partners", filters.get("partner"), to_int_tuple(raw.get("partner_ids")), ())
        account_type_filter = filters.get("account_type") or "disabled"
        account_type = ""
        if account_type_filter != "disabled":
            account_type = raw.get("account_type") or account_type_filter
            if account_type not in ("both", "receivable", "payable"):
                ignored.append("account_type")
                account_type = account_type_filter
        elif raw.get("account_type"):
            ignored.append("account_type")
        include_draft = gated("draft", filters.get("show_draft"), to_bool(raw["include_draft"]) if "include_draft" in raw else None, False)
        unreconciled = gated("unreconciled", filters.get("unreconciled"), to_bool(raw["unreconciled_only"]) if "unreconciled_only" in raw else None, False)
        hierarchy_filter = filters.get("hierarchy") or "never"
        hierarchy = gated("hierarchy", hierarchy_filter != "never",
                          to_bool(raw["hierarchy"]) if "hierarchy" in raw else None,
                          hierarchy_filter == "by_default")
        search = clean_needle(raw.get("search")) if handler._ledgerline_search_mode() == "server" else ""

        specs = handler._ledgerline_option_specs(report) or {}
        raw_extra = raw.get("extra") if isinstance(raw.get("extra"), dict) else {}
        merged = {key: raw_extra.get(key, default) for key, default in specs.items()}
        merged = handler._ledgerline_clean_extra(report, merged) if specs else {}
        extra = tuple(sorted(merged.items()))

        # Valid journals/partners only (silently drop unknown ids)
        if journal_ids:
            journal_ids = tuple(sorted(self.env["account.journal"].search([("id", "in", list(journal_ids))]).ids))
        if partner_ids:
            partner_ids = tuple(sorted(self.env["res.partner"].with_context(active_test=False).search(
                [("id", "in", list(partner_ids))]).ids))

        options = ReportOptions(
            report_id=report.id,
            root_report_id=self.id,
            period_mode="single" if single else "range",
            preset=preset,
            date_from=date_from,
            date_to=date_to,
            comparison_mode=cmp_mode,
            comparison_count=cmp_count,
            journal_ids=journal_ids,
            partner_ids=partner_ids,
            account_type=account_type,
            include_draft=bool(include_draft),
            unreconciled_only=bool(unreconciled),
            hierarchy=bool(hierarchy),
            company_ids=company_ids,
            search=search,
            extra=extra,
        )
        meta = {
            "id": report.id,
            "root_id": self.id,
            "main_id": main_report.id,
            # The title names the report whose figures are displayed: the variant when one is
            # computed (the one the user picked, the country variant of BR-TX-03 or the
            # fallback), the report that owns the sections when a section is displayed.
            "name": main_report.name,
            "search_mode": handler._ledgerline_search_mode(),
            "search_bar": compiled["search_bar"] or handler._ledgerline_search_mode() == "server",
            "load_more_limit": paging.clamp_limit(compiled["load_more_limit"], 80),
            "filters": filters,
            "variants": [{"id": v.id, "name": v.display_name} for v in variants] if len(variants) > 1 else [],
            "sections": [{"id": s.id, "name": s.name} for s in sections],
            "currency_id": company.currency_id.id,
            "currency_name": company.currency_id.name,
            "default_preset": compiled["default_opening_date_filter"] or "this_month",
            "export_threshold": company.ledgerline_export_threshold,
            "pdf_max_rows": company.ledgerline_pdf_max_rows,
            "warnings": warnings,
            "_versions": versions,
        }

        def complete(meta=meta, companies=companies, report=report, handler=handler, specs=specs):
            """Parts of the header only needed when the figures are computed
            (a cache hit returns the header stored with the figures)."""
            meta.update({
                "company_names": companies.mapped("name"),
                "option_choices": handler._ledgerline_option_choices(report) if specs else {},
                "can_edit_external": self.env.user.has_group("account.group_account_manager"),
            })
            meta.pop("_complete", None)
            return meta

        meta["_complete"] = complete
        return options, sorted(set(ignored)), report, compiled, meta

    def _ledgerline_computation(self, raw_options, complete_meta=True):
        options, ignored, report, compiled, meta = self._ledgerline_normalize_options(raw_options)
        if complete_meta:
            meta["_complete"]()
            meta.pop("_versions", None)
        handler = report._ledgerline_get_handler()

        def compile_other(report_id):
            other = self.browse(report_id).exists()
            if not other:
                raise formulas.FormulaError(f"Unknown report {report_id}")
            return other._ledgerline_compiled()

        comp = Computation(report, compiled, options, handler, compile_other=compile_other)
        return comp, ignored, meta

    def _ledgerline_check_access(self):
        self.ensure_one()
        # §8: reports are for Read-only and above. Odoo 20 also lets Basic read account.report and the journal
        # items (bank reconciliation), so the model rights alone would open every report to Basic users.
        if not self.env.su and not self.env.user.has_group("account.group_account_readonly"):
            raise AccessError(self.env._("Reports are available to accounting users with read-only access or more."))
        self.check_access("read")
        self.env["account.move.line"].check_access("read")

    # ------------------------------------------------------------------ #
    # RPC
    # ------------------------------------------------------------------ #
    @api.readonly
    def ledgerline_get_report(self, options=None, token=None, refresh=False):
        """Compute (or read from cache) the report for ``options``.

        :return: payload dict (`05` §3.1.1 step 7) or ``{"cancelled": True}``.
        """
        self._ledgerline_check_access()
        started = time.perf_counter()
        comp, ignored, meta = self._ledgerline_computation(options, complete_meta=False)
        opts = comp.options
        report = comp.report
        company = self.env.company
        cacheable = bool(company.ledgerline_cache_enabled) and not opts.include_draft and not opts.search
        fingerprint = cache.permission_fingerprint(self.env) if cacheable else None
        cacheable = cacheable and fingerprint is not None   # None: rules of this reader that the cache cannot follow
        key = None
        if cacheable:
            versions = dict(meta.pop("_versions"))
            cross_ids = self._ledgerline_cross_report_ids(comp.compiled) - set(versions)
            if cross_ids:
                versions.update(self._ledgerline_definition_versions(list(cross_ids)))
            key = cache.make_key(
                report_id=report.id,
                options_key=opts.data_key(),
                company_ids=opts.company_ids,
                lang=self.env.lang or "en_US",
                permission_fingerprint=fingerprint,
                definition_versions=versions,
            )
            if not refresh:
                hit = cache.lookup(self.env.cr, key, opts.company_ids)
                if hit:
                    entry_id, payload, _computed_at, state = hit
                    if hit.needs_touch:
                        cache.touch(self.env.registry, self.env.cr, entry_id)
                    payload.update({
                        "cache_state": state,
                        "ignored_options": ignored,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    })
                    payload["report"]["warnings"] = meta["warnings"]
                    payload["report"]["header_actions"] = self._ledgerline_header_actions(comp)
                    return payload

        meta.pop("_versions", None)
        meta["_complete"]()
        marker = cache.snapshot_marker(self.env.cr)
        try:
            with cancel.cancellable(self.env, token):
                result = comp.handler._ledgerline_compute(report, comp)
        except cancel.ComputationCancelled as cancelled:
            return {"cancelled": True, "reason": cancelled.reason}

        if opts.search and company.ledgerline_cache_enabled and not opts.include_draft:
            self._ledgerline_attach_all_lines(comp, result["lines"])
        payload = {
            "report": meta,
            "options": opts.to_client(),
            "column_groups": [
                {"key": g["key"], "label": g["label"],
                 "date_from": g["date_from"].isoformat(), "date_to": g["date_to"].isoformat()}
                for g in comp.column_groups
            ],
            "columns": result["columns"],
            "lines": result["lines"],
            "warnings": result.get("warnings", []),
            "search": result.get("search"),
            "computed_at": fields.Datetime.to_string(marker[2]),
            "cache_state": "fresh" if cacheable else "uncached",
            "flag_count": sum(len(line.get("fl") or {}) for line in result["lines"]),
        }
        if comp.flag_log:
            _logger.info("Ledgerline: report %s computed with %s flagged cells: %s",
                         report.id, len(comp.flag_log), comp.flag_log[:20])
        if cacheable:
            cache.store(
                self.env.registry, self.env.cr, key=key, report_id=report.id, company_id=company.id,
                company_ids=opts.company_ids, marker=marker, payload=payload,
                definition_version=str(versions.get(report.id, "")),
            )
        payload["ignored_options"] = ignored
        payload["report"] = dict(payload["report"], header_actions=self._ledgerline_header_actions(comp))
        payload["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
        return payload

    def _ledgerline_attach_all_lines(self, comp, lines):
        """BR-SR-02: while searching, show the totals of all lines (subtitle) when
        the unfiltered figures are in the cache — never recomputed for that."""
        opts = comp.options
        fingerprint = cache.permission_fingerprint(self.env)
        if fingerprint is None:
            return
        versions = self._ledgerline_definition_versions([comp.report.id, *self._ledgerline_cross_report_ids(comp.compiled)])
        key = cache.make_key(
            report_id=comp.report.id,
            options_key=dataclasses.replace(opts, search="").data_key(),
            company_ids=opts.company_ids,
            lang=self.env.lang or "en_US",
            permission_fingerprint=fingerprint,
            definition_versions=versions,
        )
        hit = cache.lookup(self.env.cr, key, opts.company_ids)
        if not hit:
            return
        all_lines = {line["id"]: line["v"] for line in hit[1].get("lines", [])}
        for line in lines:
            if line["id"] in all_lines:
                line["all_v"] = all_lines[line["id"]]

    @api.readonly
    def ledgerline_get_page(self, options=None, line_id=None, cursor=None, direction="first", limit=None, token=None,
                            sort="date"):
        """One page of detail lines of a group line (keyset, BR-PG-01..05)."""
        self._ledgerline_check_access()
        if direction not in paging.DIRECTIONS:
            raise UserError(self.env._("Unknown page direction."))
        comp, _ignored, meta = self._ledgerline_computation(options)
        limit = paging.clamp_limit(limit, meta["load_more_limit"])
        # A page is one index-backed keyset query (a few ms, P-06/P-07): no
        # cancellation wrapper, which would add five round trips per page.
        return comp.handler._ledgerline_page(comp.report, comp, line_id, cursor, direction, limit, sort)

    @api.readonly
    def ledgerline_get_group_summaries(self, options=None, line_ids=None, limit=None, token=None):
        """First page of several groups in a fixed number of queries
        (*Unfold all*, BR-PG-06): ``{line_id: page}``.

        :param line_ids: ``[{"line_id": str, "cursor": signed first cursor}]``
            (plain line id strings are accepted too)
        """
        self._ledgerline_check_access()
        comp, _ignored, meta = self._ledgerline_computation(options)
        limit = paging.clamp_limit(limit, meta["load_more_limit"])
        groups = []
        for item in (line_ids or [])[:200]:
            if isinstance(item, str):
                groups.append({"line_id": item, "cursor": None})
            elif isinstance(item, dict) and isinstance(item.get("line_id"), str):
                groups.append({"line_id": item["line_id"], "cursor": item.get("cursor")})
        try:
            with cancel.cancellable(self.env, token):
                return comp.handler._ledgerline_first_pages(comp.report, comp, groups, limit)
        except cancel.ComputationCancelled as cancelled:
            return {"cancelled": True, "reason": cancelled.reason}

    @api.readonly
    def ledgerline_search(self, options=None, needle="", token=None):
        """Server search (BR-SR-01..03): same as get_report with ``search``."""
        options = dict(options or {}, search=needle)
        return self.ledgerline_get_report(options, token=token)

    def _ledgerline_header_actions(self, comp):
        """Header buttons declared by the handler (user dependent: never cached)."""
        actions = comp.handler._ledgerline_header_actions(comp.report, comp) or []
        return [
            {"key": a["key"], "label": a["label"], "primary": bool(a.get("primary"))}
            for a in actions
            if isinstance(a, dict) and a.get("key") and str(a["key"]).isidentifier()
        ]

    def ledgerline_header_action(self, options=None, key=None):
        """Run a header button of the report (`05` §3.1.10, §17.5.5)."""
        self._ledgerline_check_access()
        comp, _ignored, _meta = self._ledgerline_computation(options)
        declared = {a["key"] for a in self._ledgerline_header_actions(comp)}
        method = getattr(comp.handler, f"_ledgerline_header_action_{key}", None) if key in declared else None
        if not method:
            raise UserError(self.env._("This action is not available on this report."))
        return method(comp.report, comp)

    # ------------------------------------------------------------------ #
    # Row actions, explanation of a figure (S-02), manual values (Q-BA-07)
    # ------------------------------------------------------------------ #
    def ledgerline_line_action(self, options=None, line_id=None, key=None):
        """Run a row menu action (⋮) declared by the handler."""
        self._ledgerline_check_access()
        comp, _ignored, _meta = self._ledgerline_computation(options)
        method = getattr(comp.handler, f"_ledgerline_line_action_{key}", None) if str(key).isidentifier() else None
        if not method:
            raise UserError(self.env._("This action is not available on this line."))
        result = method(comp.report, comp, line_id)
        if isinstance(result, Domain):
            action = self.env["ir.actions.act_window"]._for_xml_id("account.action_account_moves_all")
            action.update({"name": self.env._("Journal Items"), "domain": list(result), "context": {"create": 0},
                           "views": [(False, "list"), (False, "form")]})
            return action
        return result

    @api.readonly
    def ledgerline_explain(self, options=None, line_id=None, column_key=None):
        """Terms of an aggregation figure (BR-AU-02, S-02 popover)."""
        self._ledgerline_check_access()
        comp, _ignored, _meta = self._ledgerline_computation(options)
        group_key, _sep, label = (column_key or "").partition(":")
        try:
            report_line_id = int((line_id or "").split("/")[0][1:])
        except ValueError:
            raise UserError(self.env._("This figure has no explanation.")) from None
        compiled = comp.compiled
        expr_id = compiled["line_expr"].get(report_line_id, {}).get(label)
        if not expr_id or compiled["expressions"][expr_id]["engine"] != "aggregation":
            raise UserError(self.env._("This figure has no explanation."))
        expr = compiled["expressions"][expr_id]
        results = comp.evaluate_definition()
        report_id = compiled["id"]
        terms = []
        if expr["formula"] == "sum_children":
            line = compiled["lines"][compiled["line_index"][report_line_id]]
            pairs = [("+", compiled["lines"][compiled["line_index"][c]]["code"], label) for c in line["children"]]
        else:
            pairs, op = [], "+"
            for kind, value in formulas.tokenize(expr["formula"]):
                if kind == "op" and value in "+-*/":
                    op = value
                elif kind == "term":
                    pairs.append((op, value[0], value[1]))
                    op = "+"
                elif kind == "num":
                    terms.append({"op": op, "name": str(value), "value": value, "line_id": False})
                    op = "+"
        for op, code, term_label in pairs:
            line_ref = compiled["code_line"].get(code)
            term_expr = compiled["line_expr"].get(line_ref, {}).get(term_label) if line_ref else None
            value = results.get((report_id, term_expr, None), group_key)["total"] if term_expr else None
            name = compiled["lines"][compiled["line_index"][line_ref]]["name"] if line_ref else code
            if term_label != "balance":
                name = f"{name} ({term_label})"
            terms.append({"op": op, "name": name, "value": value, "line_id": f"L{line_ref}" if line_ref else False,
                          "auditable": bool(term_expr and compiled["expressions"][term_expr]["engine"]
                                            in ("domain", "account_codes", "tax_tags"))})
        total = results.get((report_id, expr_id, None), group_key)["total"]
        sub = formulas.parse_aggregation_subformula(expr["subformula"])
        return {"line": compiled["lines"][compiled["line_index"][report_line_id]]["name"], "formula": expr["formula"],
                "condition": expr["subformula"] if sub["kind"] != "none" else "", "terms": terms, "total": total}

    def ledgerline_set_external_value(self, options=None, line_id=None, column_key=None, value=None):
        """Edit a manual value cell (Q-BA-07; carryover is v1.1)."""
        self._ledgerline_check_access()
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Only accounting administrators can change manual values."))
        comp, _ignored, _meta = self._ledgerline_computation(options)
        group_key, _sep, label = (column_key or "").partition(":")
        group = next((g for g in comp.column_groups if g["key"] == group_key), None)
        try:
            report_line_id = int((line_id or "").split("/")[0][1:])
        except ValueError:
            report_line_id = 0
        compiled = comp.compiled
        expr_id = compiled["line_expr"].get(report_line_id, {}).get(label)
        expr = compiled["expressions"].get(expr_id) if expr_id else None
        mode, opts = formulas.parse_external(expr["formula"], expr["subformula"]) if expr else (None, {})
        if not group or not expr or expr["engine"] != "external" or not mode or not opts.get("editable"):
            raise UserError(self.env._("This figure cannot be edited."))
        is_text = expr["figure_type"] == "string"
        External = self.env["account.report.external.value"]
        date_to = group["date_to"]
        vals = {"name": compiled["lines"][compiled["line_index"][report_line_id]]["name"],
                "target_report_expression_id": expr_id, "company_id": comp.company.id, "date": date_to}
        if is_text:
            existing = External.search([("target_report_expression_id", "=", expr_id), ("date", "=", date_to),
                                        ("company_id", "=", comp.company.id)], limit=1)
            if existing:
                existing.text_value = value or ""
            else:
                External.create(dict(vals, text_value=value or ""))
            return True
        try:
            number = float(value or 0.0)
        except (TypeError, ValueError):
            raise UserError(self.env._("Enter a number.")) from None
        if opts.get("rounding") is not None:
            number = float_round(number, precision_digits=opts["rounding"])
        if mode == "most_recent":
            existing = External.search([("target_report_expression_id", "=", expr_id), ("date", "=", date_to),
                                        ("company_id", "=", comp.company.id)], limit=1)
            if existing:
                existing.value = number
            else:
                External.create(dict(vals, value=number))
        else:
            current = comp.evaluate_definition().get((compiled["id"], expr_id, None), group_key)["total"] or 0.0
            difference = number - current
            if not comp.is_zero(difference):
                External.create(dict(vals, value=difference, name=self.env._("%s (adjustment)", vals["name"])))
        return True

    # ------------------------------------------------------------------ #
    # Export (BR-EX-01..08, `05` §3.2)
    # ------------------------------------------------------------------ #
    def _ledgerline_export_source(self, options, display):
        display = display if isinstance(display, dict) else {}
        return export.ExportSource(
            self, options, unfolded=[u for u in display.get("unfolded") or [] if isinstance(u, str)],
            unfold_all=bool(display.get("unfold_all")), hide_zero=bool(display.get("hide_zero")),
            rounding=display.get("rounding") or "u")

    @api.readonly
    def ledgerline_estimate_export(self, options=None, display=None):
        """Rows of the file and how it will be produced (BR-EX-01..03)."""
        self._ledgerline_check_access()
        source = self._ledgerline_export_source(options, display)
        rows = source.estimate()
        company = self.env.company
        return {
            "rows": rows,
            "mode": "instant" if rows <= company.ledgerline_export_threshold else "background",
            "pdf_allowed": rows <= company.ledgerline_pdf_max_rows,
            "pdf_max_rows": company.ledgerline_pdf_max_rows,
        }

    def ledgerline_export(self, options=None, file_format="xlsx", display=None):
        """Export now (small) or queue a background job (large)."""
        self._ledgerline_check_access()
        if file_format not in ("pdf", "xlsx", "csv"):
            raise UserError(self.env._("Unknown file format."))
        source = self._ledgerline_export_source(options, display)
        rows = source.estimate()
        company = self.env.company
        if file_format == "pdf" and rows > company.ledgerline_pdf_max_rows:
            return {"mode": "too_large_for_pdf", "rows": rows, "pdf_max_rows": company.ledgerline_pdf_max_rows}
        opts = source.comp.options
        summary = " · ".join(filter(None, [
            source.comp.column_groups[0]["label"],
            self.env._("%s comparison periods", opts.comparison_count) if opts.comparison_count else "",
            self.env._("Includes draft entries") if opts.include_draft else "",
            self.env._('Search: "%s"', opts.search) if opts.search else "",
        ]))
        display = display if isinstance(display, dict) else {}
        job = self.env["ledgerline.export.job"].create({
            "report_id": source.comp.report.id,
            "file_format": file_format,
            "options": {"data": options or {}, "unfolded": display.get("unfolded") or [],
                        "unfold_all": bool(display.get("unfold_all")), "hide_zero": bool(display.get("hide_zero")),
                        "rounding": display.get("rounding") or "u", "company_ids": list(opts.company_ids),
                        "root_report_id": self.id},
            "options_summary": summary,
            "rows_estimated": rows,
            "lang": self.env.lang,
        })
        if rows <= company.ledgerline_export_threshold:
            job._ledgerline_run_one()
            if job.state != "done":
                raise UserError(job.error_message or self.env._("The export failed."))
            return {"mode": "instant", "rows": job.rows_done, "action": job.action_download()}
        self.env.ref("ledgerline_reports.ir_cron_ledgerline_export_runner")._trigger()
        return {"mode": "background", "job_id": job.id, "rows": rows, "name": job.name}

    @api.model
    def ledgerline_cancel(self, token):
        """Cancel the running computation tagged ``token`` of the current user."""
        return cancel.cancel(self.env, token)

    @api.readonly
    def ledgerline_audit(self, options=None, line_id=None, column_key=None):
        """Action listing the journal items behind a figure (BR-AU-01)."""
        self._ledgerline_check_access()
        comp, _ignored, _meta = self._ledgerline_computation(options)
        group_key, _sep, label = (column_key or "").partition(":")
        group = next((g for g in comp.column_groups if g["key"] == group_key), None)
        column = {"group": group, "group_key": group_key, "label": label}
        domain = comp.handler._ledgerline_audit_domain(comp.report, comp, line_id, column)
        if domain is None and group is not None:
            domain = self._ledgerline_definition_audit_domain(comp, line_id, column)
        if domain is None:
            raise UserError(self.env._("This figure cannot be traced to journal items."))
        action = self.env["ir.actions.act_window"]._for_xml_id("account.action_account_moves_all")
        action.update({
            "name": self.env._("Journal Items"),
            "domain": list(domain),
            "context": {"search_default_posted": 0, "create": 0},
            "views": [(False, "list"), (False, "form")],
        })
        return action

    def _ledgerline_definition_audit_domain(self, comp, line_id, column):
        """Audit domain of a definition line cell (domain/account_codes/tax_tags)."""
        if not line_id or not line_id.startswith("L"):
            return None
        parts = line_id.split("/")
        try:
            report_line_id = int(parts[0][1:])
        except ValueError:
            return None
        compiled = comp.compiled
        expr_id = compiled["line_expr"].get(report_line_id, {}).get(column["label"])
        if not expr_id:
            return None
        expr = compiled["expressions"][expr_id]
        lo, hi = comp.interval(expr["date_scope"], column["group"])
        domain = comp.base_domain(lo, hi)
        if lo is not None and lo > hi:
            return Domain.FALSE
        engine = expr["engine"]
        if engine == "domain":
            domain &= Domain(ast.literal_eval(expr["formula"]))
        elif engine == "account_codes":
            accounts = self.env["account.account"].with_context(active_test=False)
            account_ids = set()
            for term in formulas.parse_account_codes(expr["formula"]):
                if term["tag"]:
                    tag = self.env.ref(term["tag"], raise_if_not_found=False) if not term["tag"].isdigit() else None
                    tag_id = int(term["tag"]) if term["tag"].isdigit() else (tag.id if tag else 0)
                    account_ids |= set(accounts.search([("tag_ids", "in", [tag_id])]).ids)
                else:
                    candidates = accounts.search([("code", "=like", f"{term['prefix']}%")])
                    account_ids |= {a.id for a in candidates if formulas.code_matches(a.code, term)}
            domain &= Domain("account_id", "in", sorted(account_ids))
        elif engine == "tax_tags":
            name = " ".join(expr["formula"].split()).lstrip("-")
            tags = self.env["account.account.tag"]._get_tax_tags(name, compiled["country_id"])
            domain &= Domain("tax_tag_ids", "in", tags.ids)
        else:
            return None
        for part in parts[1:]:
            fname, _sep, value = part.partition(":")
            if fname not in self.env["account.move.line"]._fields:
                return None
            value = False if value == "none" else value
            field = self.env["account.move.line"]._fields[fname]
            if field.type in ("many2one", "integer") and value:
                value = int(value)
            domain &= Domain(fname, "=", value)
        return domain
