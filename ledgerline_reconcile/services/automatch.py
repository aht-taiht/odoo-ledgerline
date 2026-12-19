# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Auto-match of bank transactions (BR-AM-01..07, `05` §3.3.3).

For each transaction, in this order (BR-AM-02); the first *certain* step reconciles and stops:
    1. find the partner (bank account number, name, reconciliation model mapping)
    2. pending payment on the journal's outstanding accounts, same amount
    3. invoices/bills whose number or reference is in the label, with matching rules tolerance
    4. reconciliation models triggered automatically
    5. otherwise store the best suggestion (shown at once in the workspace)
"""
import hashlib
import re

from odoo.fields import Domain

from .candidates import fetch_candidates, label_tokens
from .reconcile_service import BankReconcileService

SPACES_RE = re.compile(r"\s+")


def sanitize_account_number(number):
    return re.sub(r"\W+", "", number or "").upper()


def st_line_fingerprint(st_line):
    parts = (
        st_line.amount, st_line.amount_currency, st_line.date, st_line.partner_id.id, st_line.payment_ref or "",
        st_line.is_reconciled, st_line.move_id.review_state, st_line.amount_residual,
    )
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()


def candidates_fingerprint(amls, model=None):
    parts = [f"{aml.id}:{aml.amount_residual}:{aml.reconciled}" for aml in amls.sorted("id")]
    if model:
        parts.append(f"m{model.id}:{model.write_date}:{model.active}")
    return hashlib.sha1("|".join(parts).encode()).hexdigest()


class AutoMatcher:
    """Stateless per transaction; caches the company's models between transactions of a batch."""

    def __init__(self, env, company):
        self.env = env(context=dict(env.context, allowed_company_ids=[company.id, *[
            cid for cid in env.context.get("allowed_company_ids", []) if cid != company.id]]))
        self.company = company
        Model = self.env["account.reconcile.model"]
        company_domain = Domain("company_id", "parent_of", company.id)
        self.matching_rules = Model.search(company_domain & Domain("rule_type", "=", "matching_rule"))
        self.auto_models = Model.search(
            company_domain & Domain("rule_type", "=", "reco_model") & Domain("trigger", "=", "auto_reconcile"))
        self.manual_models = Model.search(
            company_domain & Domain("rule_type", "=", "reco_model") & Domain("trigger", "=", "manual")
            & Domain("can_be_proposed", "=", True))
        self.partner_models = Model.search(company_domain & Domain("mapped_partner_id", "!=", False))
        self.outstanding = {}
        self.used_aml_ids = set()  # items matched in this run but maybe not reconciled yet (deferred)

    # ------------------------------------------------------------------
    # Step 1 — partner (BR-AM-03)
    # ------------------------------------------------------------------
    def find_partner(self, st_line):
        if st_line.partner_id:
            return st_line.partner_id, None
        env = self.env
        number = sanitize_account_number(st_line.account_number)
        if number:
            banks = env["res.partner.bank"].search([
                ("sanitized_account_number", "=", number),
                ("partner_id.active", "=", True),
                *env["res.partner.bank"]._check_company_domain(self.company),
            ], limit=3)
            partners = banks.partner_id.commercial_partner_id
            if len(partners) == 1:
                return partners, "partner_from_account"
        name = SPACES_RE.sub(" ", (st_line.partner_name or "").strip())
        if name:
            escaped = name.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
            partners = env["res.partner"].search([
                ("name", "=ilike", escaped),
                ("parent_id", "=", False),
                *env["res.partner"]._check_company_domain(self.company),
            ], limit=2)
            if len(partners) == 1:
                return partners, "partner_from_name"
        for model in self.partner_models:
            if model._ledgerline_is_applicable(st_line):
                return model.mapped_partner_id, "partner_from_model"
        return None, None

    # ------------------------------------------------------------------
    # Steps 2..5
    # ------------------------------------------------------------------
    def _outstanding_accounts(self, journal):
        if journal.id not in self.outstanding:
            self.outstanding[journal.id] = (
                journal._get_journal_inbound_outstanding_payment_accounts()
                | journal._get_journal_outbound_outstanding_payment_accounts()
            ).ids
        return self.outstanding[journal.id]

    def _matching_rule(self, st_line):
        for rule in self.matching_rules:
            if rule._ledgerline_is_applicable(st_line):
                return rule
        return self.env["account.reconcile.model"]

    def _within_tolerance(self, rule, diff, total, currency):
        if currency.is_zero(diff):
            return True
        if not rule or not rule.payment_tolerance:
            return False
        if rule.payment_tolerance_type == "amount":
            return currency.compare_amounts(abs(diff), rule.payment_tolerance) <= 0
        return bool(total) and abs(diff) / abs(total) * 100.0 <= rule.payment_tolerance + 1e-9

    def analyze(self, st_line, partner=None):
        """Decide what to do with one transaction, without writing anything.

        :return: dict(certain, instructions, aml_ids, model, confidence, reasons, difference)
        """
        env = self.env
        Aml = env["account.move.line"]
        service = BankReconcileService(st_line)
        currency = service.currency
        partner = partner or st_line.partner_id
        tokens = label_tokens(st_line)
        result = {"certain": False, "instructions": [], "aml_ids": [], "model": None, "confidence": None,
                  "reasons": [], "difference": 0.0}

        def items(rows):
            return Aml.browse([row["id"] for row in rows])

        # 2. Pending payments on the outstanding accounts (BR-AM-04)
        accounts = self._outstanding_accounts(st_line.journal_id)
        payments_rows = []
        if accounts:
            rows, _cursor = fetch_candidates(
                st_line, partner=None, limit=5, rank_partner=partner, exclude_ids=self.used_aml_ids,
                extra_domain=[("account_id", "in", accounts)])
            payments_rows = [r for r in rows if r["amount_match"] and (r["partner_match"] or r["ref_match"])]
            if len(payments_rows) == 1:
                return {**result, "certain": True, "confidence": "high",
                        "instructions": [{"type": "aml", "aml_id": payments_rows[0]["id"]}],
                        "aml_ids": [payments_rows[0]["id"]],
                        "reasons": ["payment_ref_in_label" if payments_rows[0]["ref_match"] else "same_amount_partner"]}

        # 3. Invoices / bills by reference + matching rules (BR-AM-05)
        ref_rows = []
        if tokens:
            rows, _cursor = fetch_candidates(
                st_line, partner=partner, limit=20, rank_partner=partner, ref_only=True, exclude_ids=self.used_aml_ids,
                extra_domain=[("account_id.account_type", "in", ("asset_receivable", "liability_payable"))])
            ref_rows = [r for r in rows if r["ref_match"]]
        if ref_rows:
            rule = self._matching_rule(st_line)
            amls = items(ref_rows)
            if rule and rule.matching_order == "new_first":
                amls = amls.sorted(lambda a: (a.date, a.id), reverse=True)
            else:
                amls = amls.sorted(lambda a: (a.date, a.id))
            instructions = [{"type": "aml", "aml_id": aml.id} for aml in amls]
            plan = service.prepare(instructions)
            diff = plan["difference"]
            total = sum(abs(line["vals"]["amount_currency"]) for line in plan["lines"] if line["kind"] == "aml")
            base = {**result, "aml_ids": amls.ids, "instructions": instructions,
                    "reasons": ["number_in_label"], "difference": -diff}
            if self._within_tolerance(rule, diff, total, currency):
                if not currency.is_zero(diff):
                    if rule.line_ids:
                        instructions = instructions + [{"type": "model", "model_id": rule.id}]
                    elif plan["options"].get("early_discount"):
                        instructions = instructions + [{"type": "early_discount"}]
                    else:
                        instructions = instructions + [{"type": "partial"}]
                    base["reasons"] = ["number_in_label", "amount_diff"]
                return {**base, "certain": True, "confidence": "high", "instructions": instructions, "model": rule or None}
            if plan["options"].get("early_discount"):
                return {**base, "certain": True, "confidence": "high",
                        "instructions": instructions + [{"type": "early_discount"}],
                        "reasons": ["number_in_label", "early_discount"]}
            return {**base, "confidence": "medium", "reasons": ["number_in_label", "amount_diff"]}

        # 4. Reconciliation models triggered automatically (BR-AM-06)
        for model in self.auto_models:
            if not model._ledgerline_is_applicable(st_line):
                continue
            instructions = [{"type": "model", "model_id": model.id}]
            plan = service.prepare(instructions)
            if plan["has_work"] and not plan["needs_choice"] and not plan["regex_failed"] \
                    and currency.is_zero(plan["difference"]):
                return {**result, "certain": True, "confidence": "high", "instructions": instructions,
                        "model": model, "reasons": ["model_matches"]}

        # 5. Suggestion (BR-AM-07)
        if len(payments_rows) > 1:
            row = payments_rows[0]
            return {**result, "confidence": "medium", "aml_ids": [row["id"]],
                    "instructions": [{"type": "aml", "aml_id": row["id"]}], "reasons": ["same_amount_partner"]}
        rows, _cursor = fetch_candidates(st_line, partner=partner, limit=3, rank_partner=partner, amount_only=True,
                                         exclude_ids=self.used_aml_ids) if partner else ([], None)
        best = [r for r in rows if r["amount_match"] and r["partner_match"]]
        if best:
            row = best[0]
            return {**result, "confidence": "medium", "aml_ids": [row["id"]],
                    "instructions": [{"type": "aml", "aml_id": row["id"]}], "reasons": ["same_amount_partner"]}
        for model in self.manual_models:
            if model._ledgerline_is_applicable(st_line):
                return {**result, "confidence": "medium", "model": model,
                        "instructions": [{"type": "model", "model_id": model.id}], "reasons": ["model_matches"]}
        return result

    # ------------------------------------------------------------------
    # Run on one transaction (auto-match run)
    # ------------------------------------------------------------------
    def process(self, st_line, run=None, deferred=None, post=None):
        """Auto-match one transaction. Returns "reconciled", "suggested" or "none".

        With ``deferred`` (a list), the reconciliation of the matched items is left to
        :meth:`reconcile_deferred` (one Community reconciliation plan per batch)."""
        partner, partner_reason = self.find_partner(st_line)
        new_partner = partner if partner and not st_line.partner_id else None
        result = self.analyze(st_line, partner=new_partner)
        if partner_reason:
            result["reasons"] = [partner_reason, *result["reasons"]]
        if result["certain"]:
            instructions = result["instructions"]
            if new_partner:
                instructions = [{"type": "set_partner", "partner_id": new_partner.id}, *instructions]
            BankReconcileService(st_line).validate(instructions, from_automatch=True, defer_reconcile=deferred)
            self.used_aml_ids.update(result["aml_ids"])
            return "reconciled"
        outcome = "suggested" if result["confidence"] else "none"
        if not result["confidence"]:
            result = {**result, "confidence": "none"}
        if post is not None and new_partner:
            post.append((st_line, new_partner, result))  # written per partner at the end of the batch
            return outcome
        if new_partner:
            # BR-AM-03: the partner found stays on the transaction
            st_line.with_context(tracking_disable=True).partner_id = new_partner
        store_suggestion(st_line, result, run=run)
        return outcome

    def flush_post(self, post, run=None):
        """Write the partners found (one write per partner: Community resynchronises the entry of every
        transaction, ~75 ms each when written one by one) then store the suggestions."""
        StLine = self.env["account.bank.statement.line"].with_context(tracking_disable=True)
        by_partner = {}
        for st_line, partner, _result in post:
            by_partner.setdefault(partner.id, []).append(st_line.id)
        for partner_id, line_ids in by_partner.items():
            StLine.browse(line_ids).write({"partner_id": partner_id})
        for st_line, _partner, result in post:
            store_suggestion(st_line, result, run=run)
        post.clear()


def reconcile_deferred(env, deferred):
    """Reconcile the pairs of a batch in one plan; on failure, transaction by transaction.

    :return: list of (st_line, error message) for transactions that could not be reconciled
        (their counterpart items are put back with the Community Undo).
    """
    if not deferred:
        return []
    Aml = env["account.move.line"]
    try:
        with env.cr.savepoint():
            Aml._reconcile_plan([pair for _st_line, pairs in deferred for pair in pairs])
        return []
    except Exception:  # noqa: BLE001 — fall back to one transaction at a time
        env.invalidate_all()
    failed = []
    for st_line, pairs in deferred:
        try:
            with env.cr.savepoint():
                Aml._reconcile_plan(pairs)
        except Exception as error:  # noqa: BLE001 — logged on the run, the batch goes on
            env.invalidate_all()
            failed.append((st_line, str(error.args[0] if error.args else error)))
            with env.cr.savepoint():
                st_line.action_undo_reconciliation()
    return failed


def store_suggestion(st_line, result, run=None, partner=None):
    """Upsert the suggestion of a transaction (one per transaction)."""
    env = st_line.env
    Suggestion = env["ledgerline.match.suggestion"].sudo()  # sudo: technical cache, rights checked by callers
    amls = env["account.move.line"].browse(result["aml_ids"])
    model = result.get("model") or env["account.reconcile.model"]
    vals = {
        "st_line_id": st_line.id,
        "kind": "items" if result["aml_ids"] or not result.get("model") else "model",
        "move_line_ids": [(6, 0, amls.ids)],
        "reco_model_id": model.id if not result["aml_ids"] else False,
        "partner_id": partner.id if partner else False,
        "confidence": result["confidence"],
        "reason_codes": result["reasons"],
        "instructions": result["instructions"],
        "amount_difference": result.get("difference") or 0.0,
        "st_line_fingerprint": st_line_fingerprint(st_line),
        "candidates_fingerprint": candidates_fingerprint(amls, model if not result["aml_ids"] else None),
        "run_id": run.id if run else False,
        "computed_at": env.cr.now(),
    }
    existing = Suggestion.search([("st_line_id", "=", st_line.id)], limit=1)
    if existing:
        existing.write(vals)
        return existing
    return Suggestion.create(vals)
