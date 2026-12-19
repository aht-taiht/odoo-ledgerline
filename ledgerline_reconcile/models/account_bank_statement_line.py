# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import float_compare, format_date

from ..services.automatch import (
    AutoMatcher,
    candidates_fingerprint,
    st_line_fingerprint,
    store_suggestion,
)
from ..services.candidates import PAGE_SIZE, fetch_candidates, reason_codes
from ..services.reconcile_service import BankReconcileService

GUARDED_FIELDS = ("amount", "amount_currency", "foreign_currency_id", "date", "journal_id")
WORKSPACE_PAGE = 80


def reason_labels(env):
    _ = env._
    return {
        "number_in_label": _("Invoice number found in label"),
        "payment_ref_in_label": _("Payment reference found in label"),
        "same_amount_partner": _("Same amount and partner"),
        "same_amount": _("Same amount"),
        "same_partner": _("Same partner"),
        "amount_diff": _("Amount differs"),
        "partner_from_account": _("Partner found from bank account"),
        "partner_from_name": _("Partner found from name"),
        "partner_from_model": _("Partner found from a reconciliation model"),
        "model_matches": _("Reconciliation model matches"),
        "early_discount": _("Early payment discount"),
    }


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    ledgerline_suggestion_ids = fields.One2many("ledgerline.match.suggestion", "st_line_id", string="Suggestions")
    ledgerline_import_key = fields.Char(index="btree_not_null", copy=False, readonly=True,
                                        help="Duplicate detection key of imported transactions.")
    ledgerline_match_state = fields.Selection(
        [("to_reconcile", "To reconcile"), ("suggested", "Suggested"), ("to_review", "To review"),
         ("reconciled", "Reconciled"), ("partial", "Partially matched")],
        string="Reconciliation status", compute="_compute_ledgerline_match_state",
    )

    @api.depends("is_reconciled", "amount_residual", "move_id.review_state", "ledgerline_suggestion_ids")
    def _compute_ledgerline_match_state(self):
        for st_line in self:
            st_line.ledgerline_match_state = st_line._ledgerline_state()

    def _ledgerline_state(self, has_suggestion=None):
        self.ensure_one()
        if self.move_id.review_state in ("todo", "anomaly"):
            return "to_review"
        if self.is_reconciled:
            return "reconciled"
        currency = self.foreign_currency_id or self.currency_id
        total = self.amount_currency if self.foreign_currency_id else self.amount
        if float_compare(abs(self.amount_residual), abs(total), precision_rounding=currency.rounding or 0.01) < 0:
            return "partial"
        if has_suggestion if has_suggestion is not None else bool(
                self.ledgerline_suggestion_ids.filtered(lambda s: s.confidence != "none")):
            return "suggested"
        return "to_reconcile"

    def write(self, vals):
        """BR-BK-09: amount, date and journal of a reconciled transaction are frozen."""
        if not self.env.context.get("skip_account_move_synchronization") and any(f in vals for f in GUARDED_FIELDS):
            for st_line in self.filtered("is_reconciled"):
                for fname in GUARDED_FIELDS:
                    if fname not in vals:
                        continue
                    field = self._fields[fname]
                    new = field.convert_to_cache(vals[fname], st_line)
                    old = st_line[fname]
                    old = old.id if hasattr(old, "id") else old
                    new = new if not hasattr(new, "id") else new.id
                    if fname in ("amount", "amount_currency"):
                        if float_compare(old or 0.0, new or 0.0, precision_digits=6):
                            raise UserError(self.env._("Undo the reconciliation first."))
                    elif (old or False) != (new or False):
                        raise UserError(self.env._("Undo the reconciliation first."))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Workspace: list (left pane)
    # ------------------------------------------------------------------
    def _ledgerline_rows(self):
        suggestions = {
            s.st_line_id.id: s for s in self.env["ledgerline.match.suggestion"].sudo().search(  # sudo: cache read
                [("st_line_id", "in", self.ids)])
        }
        rows = []
        for st_line in self:
            suggestion = suggestions.get(st_line.id)
            if suggestion and (st_line.is_reconciled or suggestion.confidence == "none"
                               or suggestion.st_line_fingerprint != st_line_fingerprint(st_line)):
                suggestion = None
            state = st_line._ledgerline_state(has_suggestion=bool(suggestion))
            currency = st_line.currency_id
            rows.append({
                "id": st_line.id,
                "date": fields.Date.to_string(st_line.date),
                "date_label": format_date(self.env, st_line.date),
                "payment_ref": st_line.payment_ref or "",
                "amount": st_line.amount,
                "amount_formatted": currency.format(st_line.amount),
                "foreign_formatted": st_line.foreign_currency_id.format(st_line.amount_currency)
                if st_line.foreign_currency_id else "",
                "partner_id": st_line.partner_id.id or False,
                "partner_name": st_line.partner_id.display_name or st_line.partner_name or "",
                "has_partner": bool(st_line.partner_id),
                "state": state,
                "suggestion": suggestion and {
                    "confidence": suggestion.confidence,
                    "kind": suggestion.kind,
                    "model_name": suggestion.reco_model_id.display_name or "",
                } or False,
                "statement_id": st_line.statement_id.id or False,
                "statement_name": st_line.statement_id.display_name or "",
                "journal_id": st_line.journal_id.id,
                "is_reconciled": st_line.is_reconciled,
            })
        return rows

    @api.model
    def ledgerline_workspace_load(self, domain=None, scope_domain=None, cursor=None, limit=WORKSPACE_PAGE):
        """One keyset page of transactions (oldest first) + tab counters (S-04 left pane)."""
        self.check_access("read")
        domain = Domain(domain or [])
        page_domain = domain & Domain("internal_index", ">", cursor) if cursor else domain
        records = self.search(page_domain, order="internal_index", limit=limit + 1)
        next_cursor = records[limit - 1].internal_index if len(records) > limit else False
        records = records[:limit]
        result = {"rows": records._ledgerline_rows(), "next_cursor": next_cursor}
        if scope_domain is not None:
            result["counts"] = self._ledgerline_counts(Domain(scope_domain))
        return result

    @api.model
    def _ledgerline_counts(self, scope):
        open_domain = Domain("is_reconciled", "=", False) & Domain("move_id.review_state", "not in", ("todo", "anomaly"))
        return {
            "to_reconcile": self.search_count(scope & open_domain),
            "suggested": self.search_count(
                scope & open_domain & Domain("ledgerline_suggestion_ids.confidence", "in", ("high", "medium"))),
            "to_review": self.search_count(scope & Domain("move_id.review_state", "in", ("todo", "anomaly"))),
            "reconciled": self.search_count(scope & Domain("is_reconciled", "=", True)),
            "all": self.search_count(scope),
        }

    @api.model
    def ledgerline_workspace_info(self, journal_id=None, statement_id=None):
        """Journals switcher, rights, and the default journal (most to reconcile) of the workspace."""
        journals = self.env["account.journal"]._ledgerline_bank_journals_summary()
        if not journal_id and journals:
            journal_id = max(journals, key=lambda j: j["to_reconcile"])["id"]
        statement = self.env["account.bank.statement"].browse(statement_id).exists() if statement_id else False
        return {
            "journals": journals,
            "journal_id": journal_id or False,
            "statement": statement and {"id": statement.id, "name": statement.display_name} or False,
            "can_edit": self.env["account.bank.statement.line"].has_access("write"),
            "can_import": self.env["ledgerline.statement.import"].has_access("create"),
            "is_admin": self.env.user.has_group("account.group_account_manager"),
        }

    @api.model
    def ledgerline_statement_summary(self, journal_id, statement_id=None):
        """Statement strip (BR-BK-11): the given statement or the latest one of the journal."""
        Statement = self.env["account.bank.statement"]
        statement = Statement.browse(statement_id).exists() if statement_id else Statement.search(
            [("journal_id", "=", journal_id)], order="first_line_index desc, id desc", limit=1)
        if not statement:
            return False
        currency = statement.currency_id
        amounts = statement.line_ids.filtered(lambda l: l.state == "posted").mapped("amount")
        money_in = sum(a for a in amounts if a > 0)
        money_out = sum(a for a in amounts if a < 0)
        difference = currency.round(statement.balance_end_real - statement.balance_end)
        return {
            "id": statement.id,
            "name": statement.display_name,
            "balance_start": currency.format(statement.balance_start),
            "money_in": currency.format(money_in),
            "money_out": currency.format(money_out),
            "balance_end": currency.format(statement.balance_end),
            "balance_end_real": currency.format(statement.balance_end_real),
            "difference": currency.format(abs(difference)),
            "balanced": currency.is_zero(difference) and statement.is_valid,
            "is_valid": statement.is_valid,
            "is_complete": statement.is_complete,
            "problem": statement.problem_description or "",
        }

    # ------------------------------------------------------------------
    # Workspace: selected transaction (right pane)
    # ------------------------------------------------------------------
    def _ledgerline_suggestion(self):
        """Stored suggestion if still valid (fingerprints), else computed now and stored (BR-AM-07)."""
        self.ensure_one()
        if self.is_reconciled:
            return False
        Suggestion = self.env["ledgerline.match.suggestion"].sudo()  # sudo: technical cache
        suggestion = Suggestion.search([("st_line_id", "=", self.id)], limit=1)
        if suggestion:
            model = suggestion.reco_model_id if suggestion.kind == "model" else None
            if suggestion.st_line_fingerprint == st_line_fingerprint(self) and \
                    suggestion.candidates_fingerprint == candidates_fingerprint(suggestion.move_line_ids, model) and \
                    not any(suggestion.move_line_ids.mapped("reconciled")):
                return suggestion if suggestion.confidence != "none" else False
            suggestion.unlink()
        if self.move_id.review_state in ("todo", "anomaly"):
            return False
        matcher = AutoMatcher(self.env, self.company_id)
        partner, partner_reason = matcher.find_partner(self)
        result = matcher.analyze(self, partner=partner if not self.partner_id else None)
        if partner_reason and result["confidence"]:
            result["reasons"] = [partner_reason, *result["reasons"]]
        if not result["confidence"]:
            if partner and not self.partner_id:
                result = {**result, "confidence": "medium", "reasons": [partner_reason]}
            else:
                result = {**result, "confidence": "none"}
        suggestion = store_suggestion(self, result, partner=partner if not self.partner_id else None)
        return suggestion if suggestion.confidence != "none" else False

    def _ledgerline_candidate_rows(self, amls, reasons_by_id=None):
        reasons_by_id = reasons_by_id or {}
        labels = reason_labels(self.env)
        rows = []
        for aml in amls:
            codes = reasons_by_id.get(aml.id, [])
            rows.append({
                "id": aml.id,
                "move_id": aml.move_id.id,
                "move_name": aml.move_id.display_name,
                "name": aml.name or "",
                "ref": aml.ref or aml.move_id.payment_reference or "",
                "partner_id": aml.partner_id.id or False,
                "partner_name": aml.partner_id.display_name or "",
                "date": format_date(self.env, aml.date),
                "date_maturity": format_date(self.env, aml.date_maturity) if aml.date_maturity else "",
                "overdue": bool(aml.date_maturity and aml.date_maturity < self.date),
                "account": aml.account_id.code or aml.account_id.display_name,
                "amount": aml.amount_residual_currency,
                "amount_formatted": aml.currency_id.format(aml.amount_residual_currency),
                "company_amount_formatted": aml.company_currency_id.format(aml.amount_residual)
                if aml.currency_id != aml.company_currency_id else "",
                "currency_id": aml.currency_id.id,
                "reasons": codes,
                "reason_label": labels.get(codes[0], "") if codes else "",
            })
        return rows

    def ledgerline_get_detail(self):
        """Everything the right pane needs in one call (header, suggestion, models, locks)."""
        self.ensure_one()
        self.check_access("read")
        st_line = self
        labels = reason_labels(self.env)
        row = st_line._ledgerline_rows()[0]
        service = BankReconcileService(st_line)
        detail = {
            **row,
            "ref": st_line.ref or "",
            "account_number": st_line.account_number or "",
            "transaction_type": st_line.transaction_type or "",
            "narration": st_line.narration and str(st_line.narration) or "",
            "move_id": st_line.move_id.id,
            "move_name": st_line.move_id.display_name,
            "journal_name": st_line.journal_id.display_name,
            "date_long": format_date(self.env, st_line.date, date_format="MMM d, y"),
            "open_amount": service.transaction_amount,
            "open_amount_formatted": service.format_amount(service.transaction_amount),
            "currency_id": service.currency.id,
            "lock_message": service.lock_message() or "",
            "can_edit": st_line.has_access("write"),
            "remember_bank_account": bool(st_line.account_number),
            "suggestion": False,
            "models": [],
            "matched": [],
        }
        if st_line.is_reconciled or row["state"] == "partial":
            _liq, _susp, other = st_line._seek_for_lines()
            matched = other.matched_debit_ids.debit_move_id | other.matched_credit_ids.credit_move_id
            detail["matched"] = [{"move_id": m.id, "name": m.display_name} for m in (matched.move_id | other.move_id
                                                                                         - st_line.move_id)]
            detail["matched_accounts"] = [{"account": line.account_id.display_name, "label": line.name or "",
                                           "amount": line.currency_id.format(-line.amount_currency)}
                                          for line in other]
        if not st_line.is_reconciled:
            suggestion = st_line._ledgerline_suggestion() if row["state"] != "to_review" else False
            if suggestion:
                detail["state"] = "suggested" if row["state"] == "to_reconcile" else row["state"]
                detail["suggestion"] = {
                    "id": suggestion.id,
                    "kind": suggestion.kind,
                    "confidence": suggestion.confidence,
                    "reasons": [{"code": c, "label": labels.get(c, c), "warning": c == "amount_diff"}
                                for c in suggestion.reason_codes or []],
                    "instructions": suggestion.instructions or [],
                    "items": st_line._ledgerline_candidate_rows(suggestion.move_line_ids, {
                        aml.id: suggestion.reason_codes or [] for aml in suggestion.move_line_ids}),
                    "model": suggestion.reco_model_id and {"id": suggestion.reco_model_id.id,
                                                            "name": suggestion.reco_model_id.display_name} or False,
                    "partner": suggestion.partner_id and {"id": suggestion.partner_id.id,
                                                          "name": suggestion.partner_id.display_name} or False,
                    "difference": suggestion.amount_difference,
                    "difference_formatted": service.format_amount(abs(suggestion.amount_difference))
                    if suggestion.amount_difference else "",
                }
                if any(r["code"] == "amount_diff" for r in detail["suggestion"]["reasons"]) and suggestion.amount_difference:
                    for reason in detail["suggestion"]["reasons"]:
                        if reason["code"] == "amount_diff":
                            reason["label"] = self.env._("Amount differs by %(amount)s",
                                                         amount=detail["suggestion"]["difference_formatted"])
            models = self.env["account.reconcile.model"].search([
                ("company_id", "parent_of", st_line.company_id.id), ("rule_type", "=", "reco_model"),
                ("trigger", "=", "manual"),
            ])
            detail["models"] = sorted(
                ({"id": m.id, "name": m.display_name, "matches": m.can_be_proposed and m._ledgerline_is_applicable(st_line)}
                 for m in models),
                key=lambda m: not m["matches"],
            )
        return detail

    def ledgerline_get_candidates(self, search=None, partner_id=None, cursor=None, limit=PAGE_SIZE, exclude_ids=None):
        """Match open items tab: ranked keyset page of 40 (BR-BK-02)."""
        self.ensure_one()
        self.check_access("read")
        partner = self.env["res.partner"].browse(partner_id).exists() if partner_id else None
        likely_only = not partner and not (search or "").strip()
        rows, next_cursor, total = fetch_candidates(
            self, search=search, partner=partner, cursor=cursor, limit=limit, exclude_ids=exclude_ids or (),
            rank_partner=partner, likely_only=likely_only, with_total=not cursor,
        )
        amls = self.env["account.move.line"].browse([r["id"] for r in rows])
        reasons = {r["id"]: reason_codes(r) for r in rows}
        return {"rows": self._ledgerline_candidate_rows(amls, reasons), "next_cursor": next_cursor, "total": total,
                "likely_only": likely_only}

    def ledgerline_preview(self, instructions):
        self.ensure_one()
        self.check_access("read")
        return BankReconcileService(self).preview(instructions)

    def ledgerline_validate(self, instructions):
        """Validate (Enter). Returns the refreshed row and the notification text."""
        self.ensure_one()
        self.check_access("write")
        plan = BankReconcileService(self).validate(instructions)
        self.invalidate_recordset()
        documents = plan["amls"].move_id.mapped("display_name")
        if documents:
            message = self.env._("Reconciled — %(label)s with %(documents)s.", label=self.payment_ref or "",
                                 documents=", ".join(documents[:3]))
        else:
            message = self.env._("Reconciled — %(label)s.", label=self.payment_ref or "")
        return {"row": self._ledgerline_rows()[0], "message": message, "reconciled": self.is_reconciled}

    def ledgerline_set_partner(self, partner_id, remember_bank_account=False):
        """F-BK-06: set the partner; optionally remember the bank account number for it."""
        self.ensure_one()
        self.check_access("write")
        if self.is_reconciled:
            raise UserError(self.env._("Undo the reconciliation first."))
        _liq, _susp, other = self._seek_for_lines()
        if other:
            raise UserError(self.env._("Undo the partial reconciliation before changing the partner."))
        self.partner_id = partner_id or False
        if partner_id and remember_bank_account and self.account_number:
            self._find_or_create_bank_account()
        self.env["ledgerline.match.suggestion"].sudo().search([("st_line_id", "=", self.id)]).unlink()  # sudo: cache
        return self.ledgerline_get_detail()

    def ledgerline_toggle_review(self):
        """R: mark / clear To review (review state of the transaction's entry; excluded from auto-match)."""
        self.check_access("write")
        for st_line in self:
            move = st_line.move_id
            move._check_review_state_access(move.review_state)
            move.review_state = "no_review" if move.review_state in ("todo", "anomaly") else "todo"
        return self._ledgerline_rows()

    def ledgerline_undo(self):
        self.ensure_one()
        self.check_access("write")
        if not self.is_reconciled and self._ledgerline_state() != "partial":
            raise UserError(self.env._("This transaction is not reconciled."))
        BankReconcileService(self).undo()
        self.invalidate_recordset()
        return self._ledgerline_rows()[0]

    def ledgerline_delete(self):
        self.ensure_one()
        self.check_access("unlink")
        if self.is_reconciled:
            raise UserError(self.env._("Undo the reconciliation first."))
        self.unlink()
        return True

    @api.model
    def ledgerline_quick_create(self, vals):
        """Alt+C quick entry: Date, Label, Partner, Amount (F-BK-09)."""
        self.check_access("create")
        allowed = {"journal_id", "date", "payment_ref", "partner_id", "amount", "statement_id"}
        st_line = self.create({k: v for k, v in vals.items() if k in allowed and v not in (None, "")})
        return st_line._ledgerline_rows()[0]

    @api.model
    def ledgerline_run_automatch(self, journal_ids=None, statement_id=None):
        """Run auto-match now (manual run in the background, BR-NT-02 notification at the end)."""
        self.check_access("write")
        journals = self.env["account.journal"].browse(journal_ids or []).exists()
        statement = self.env["account.bank.statement"].browse(statement_id).exists() if statement_id else None
        run = self.env["ledgerline.automatch.run"]._ledgerline_launch("manual", journals=journals or None,
                                                                       statement=statement or None)
        return {"run_id": run.id}

    # ------------------------------------------------------------------
    # List / form actions (S-06)
    # ------------------------------------------------------------------
    def action_ledgerline_reconcile(self):
        action = self.env["ir.actions.actions"]._for_xml_id("ledgerline_reconcile.ledgerline_bank_reconcile_action")
        action["context"] = {"ledgerline_journal_id": self[:1].journal_id.id, "ledgerline_st_line_ids": self.ids}
        return action

    def action_ledgerline_mark_review(self):
        self.check_access("write")
        for move in self.move_id:
            move._check_review_state_access(move.review_state)
        self.move_id.write({"review_state": "todo"})

    def action_ledgerline_clear_review(self):
        self.check_access("write")
        moves = self.move_id.filtered(lambda m: m.review_state in ("todo", "anomaly"))
        for move in moves:
            move._check_review_state_access(move.review_state)
        moves.write({"review_state": "no_review"})

    def action_ledgerline_undo(self):
        for st_line in self.filtered("is_reconciled"):
            BankReconcileService(st_line).undo()

    def action_ledgerline_open_move(self):
        self.ensure_one()
        return self.move_id._get_records_action()
