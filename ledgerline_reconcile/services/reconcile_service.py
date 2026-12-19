# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Bank transaction reconciliation (BC-5, `05` §3.3.1).

A transaction is reconciled the Community way: the suspense item of its own journal entry is
replaced by counterpart items (``Command.delete`` + ``Command.create`` with
``skip_readonly_check``, the same pattern as ``action_undo_reconciliation``), then each
counterpart is reconciled with the chosen open item through ``account.move.line`` reconciliation
plans (``reconcile()``). Exchange differences and cash basis entries are created by Community.

Instructions (list of dicts, processed in this order):
    {"type": "set_partner", "partner_id"}
    {"type": "aml", "aml_id", "amount"?}              open item; ``amount`` = allocation (positive,
                                                      transaction currency) for a partial payment
    {"type": "account", "account_id", "label"?, "tax_ids"?, "analytic_distribution"?, "amount"?}
                                                      Post to account; ``amount`` signed like the
                                                      transaction (+ money in); missing = the rest
    {"type": "receivable_payable", "partner_id"}      the rest on the partner's receivable/payable
    {"type": "model", "model_id", "amount"?}          reconciliation model lines on the rest
    difference handling (one of):
    {"type": "early_discount"} | {"type": "partial"} | {"type": "keep_open"}
    {"type": "write_off", "account_id", "label"?, "tax_ids"?, "analytic_distribution"?}
"""
from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tools import float_is_zero, format_date

from .write_off import lines_with_taxes

DIFFERENCE_TYPES = ("early_discount", "partial", "keep_open", "write_off")


def lock_labels(env):
    return {
        "fiscalyear_lock_date": env._("Global"),
        "sale_lock_date": env._("Sales"),
        "purchase_lock_date": env._("Purchases"),
        "tax_lock_date": env._("Tax return"),
        "hard_lock_date": env._("Hard lock"),
    }


class BankReconcileService:

    def __init__(self, st_line):
        st_line.ensure_one()
        self.st_line = st_line
        self.env = st_line.env
        self.company = st_line.company_id
        self.journal = st_line.journal_id
        self.company_currency = self.company.currency_id
        self.liquidity, self.suspense, self.other = st_line._seek_for_lines()
        journal_currency = self.journal.currency_id or self.company_currency
        if self.suspense:
            self.currency = self.suspense.currency_id
            self.target_ac = self.suspense.amount_currency
            self.target_bal = self.suspense.balance
        else:
            self.currency = st_line.foreign_currency_id or journal_currency
            self.target_ac = 0.0
            self.target_bal = 0.0

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @property
    def transaction_amount(self):
        """Open amount of the transaction, signed like the bank (+ money in)."""
        return -self.target_ac

    def _to_balance(self, amount_currency):
        """Company-currency amount of a counterpart in transaction currency, at the bank rate."""
        if self.currency == self.company_currency:
            return amount_currency
        res = self.st_line._prepare_counterpart_amounts_using_st_line_rate(self.currency, 0.0, amount_currency)
        return res["balance"]

    def _is_zero(self, amount_currency):
        return self.currency.is_zero(amount_currency)

    def lock_message(self, has_tax=False):
        """BR-LK-06: the transaction date must be after every lock date of the user."""
        violated = self.company._get_violated_lock_dates(self.st_line.date, has_tax, self.journal)
        if not violated:
            return False
        lock_date, field = violated[-1]
        lock = lock_labels(self.env).get(field) or field
        return self.env._(
            "This transaction is dated %(date)s, on or before the %(lock)s lock date (%(lock_date)s). "
            "Ask an accounting administrator for a lock exception.",
            date=format_date(self.env, self.st_line.date), lock=lock, lock_date=format_date(self.env, lock_date),
        )

    def _counterpart_partner(self, partner=None):
        return partner or self.st_line.partner_id.commercial_partner_id or self.env["res.partner"]

    # ------------------------------------------------------------------
    # Plan
    # ------------------------------------------------------------------
    def prepare(self, instructions):
        """Build the replacement items for the suspense item, without writing anything."""
        env = self.env
        Aml = env["account.move.line"]
        instructions = [dict(i) for i in (instructions or [])]
        lines = []          # list of dicts: {"vals", "kind", "aml"?}
        warnings = []
        regex_failed = False
        partner_override = None

        for ins in instructions:
            if ins.get("type") == "set_partner" and ins.get("partner_id"):
                partner_override = env["res.partner"].browse(ins["partner_id"]).exists()

        def remainder():
            ac = self.currency.round(self.target_ac - sum(line["vals"]["amount_currency"] for line in lines))
            bal = self.company_currency.round(self.target_bal - sum(line["vals"]["balance"] for line in lines))
            return ac, bal

        # 1. Open items
        aml_ids = [ins["aml_id"] for ins in instructions if ins.get("type") == "aml" and ins.get("aml_id")]
        amls = Aml.browse(aml_ids).exists()
        by_id = {aml.id: aml for aml in amls}
        for ins in instructions:
            if ins.get("type") != "aml" or ins.get("aml_id") not in by_id:
                continue
            aml = by_id[ins["aml_id"]]
            if aml.reconciled:
                raise UserError(env._("%(item)s is already reconciled. Refresh the list of open items.",
                                      item=aml.move_id.display_name))
            res = self.st_line._prepare_counterpart_amounts_using_st_line_rate(
                aml.currency_id, -aml.amount_residual, -aml.amount_residual_currency,
            )
            ac, bal = res["amount_currency"], res["balance"]
            allocation = ins.get("amount")
            if allocation not in (None, False, "") and not self._is_zero(ac):
                allocation = abs(float(allocation))
                if allocation < abs(ac) and not self._is_zero(abs(ac) - allocation):
                    ratio = allocation / abs(ac)
                    ac = self.currency.round(allocation if ac > 0 else -allocation)
                    bal = self.company_currency.round(bal * ratio)
            lines.append({
                "kind": "aml", "aml": aml,
                "vals": {
                    "name": aml.name or aml.move_id.display_name,
                    "account_id": aml.account_id.id,
                    "partner_id": aml.partner_id.id,
                    "currency_id": self.currency.id,
                    "amount_currency": ac,
                    "balance": bal,
                },
            })

        # 2. Post to account (BR-BK-03): several lines, the last one without amount takes the rest
        for ins in instructions:
            if ins.get("type") != "account":
                continue
            account = env["account.account"].browse(ins.get("account_id")).exists()
            if not account:
                continue
            if ins.get("amount") not in (None, False, ""):
                ac = self.currency.round(-float(ins["amount"]))
                bal = self._to_balance(ac)
            else:
                ac, bal = remainder()
            taxes = env["account.tax"].browse(ins.get("tax_ids") or [])
            for vals in lines_with_taxes(
                env, self.company, self.currency, account=account, amount_currency=ac, balance=bal,
                label=ins.get("label") or self.st_line.payment_ref, partner=self._counterpart_partner(partner_override),
                taxes=taxes, analytic_distribution=ins.get("analytic_distribution"),
            ):
                lines.append({"kind": "account", "vals": vals})

        # 3. Receivable / Payable (advance on the partner's account)
        for ins in instructions:
            if ins.get("type") != "receivable_payable":
                continue
            partner = env["res.partner"].browse(ins.get("partner_id")).exists()
            if not partner:
                raise UserError(env._("Choose a partner to book the amount on its receivable or payable account."))
            ac, bal = remainder()
            if self._is_zero(ac):
                continue
            lines.append({"kind": "partner", "vals": self._partner_account_vals(partner, ac, bal)})

        # 4. Reconciliation model (Apply model tab, auto-match step 4)
        applied_model = env["account.reconcile.model"]
        for ins in instructions:
            if ins.get("type") != "model":
                continue
            model = env["account.reconcile.model"].browse(ins.get("model_id")).exists()
            if not model:
                continue
            applied_model = model
            ac, bal = remainder()
            specs, failed = model._ledgerline_get_write_off_specs(self.st_line, ac, amount_override=ins.get("amount"))
            regex_failed = regex_failed or failed
            for spec in specs:
                spec_bal = bal if self.currency.compare_amounts(spec["amount_currency"], ac) == 0 \
                    else self._to_balance(spec["amount_currency"])
                for vals in lines_with_taxes(
                    env, self.company, self.currency, account=spec["account"], amount_currency=spec["amount_currency"],
                    balance=spec_bal, label=spec["label"] or self.st_line.payment_ref,
                    partner=spec["partner"] or self._counterpart_partner(partner_override), taxes=spec["taxes"],
                    analytic_distribution=spec["analytic_distribution"],
                    extra_vals={"reconcile_model_id": model.id},
                ):
                    lines.append({"kind": "model", "vals": vals})
                ac, bal = remainder()

        # 5. Difference
        diff_ac, diff_bal = remainder()
        aml_lines = [line for line in lines if line["kind"] == "aml"]
        options = self._difference_options(aml_lines, diff_ac, diff_bal)
        choice = next((ins for ins in instructions if ins.get("type") in DIFFERENCE_TYPES), None)
        if choice and choice["type"] not in options:
            choice = None
        if not choice and not self._is_zero(diff_ac) and options.get("early_discount", {}).get("default"):
            choice = {"type": "early_discount"}
        keep_suspense = None
        needs_choice = False
        if not self._is_zero(diff_ac):
            if not choice:
                needs_choice = bool(lines)
                keep_suspense = (diff_ac, diff_bal)
            elif choice["type"] == "early_discount":
                for vals in options["early_discount"]["lines"]:
                    lines.append({"kind": "epd", "vals": vals})
            elif choice["type"] == "write_off":
                account = env["account.account"].browse(choice.get("account_id")).exists()
                if not account:
                    needs_choice = True
                    keep_suspense = (diff_ac, diff_bal)
                else:
                    taxes = env["account.tax"].browse(choice.get("tax_ids") or [])
                    for vals in lines_with_taxes(
                        env, self.company, self.currency, account=account, amount_currency=diff_ac, balance=diff_bal,
                        label=choice.get("label") or self.st_line.payment_ref,
                        partner=self._counterpart_partner(partner_override), taxes=taxes,
                        analytic_distribution=choice.get("analytic_distribution"),
                    ):
                        lines.append({"kind": "write_off", "vals": vals})
            elif choice["type"] == "keep_open":
                partner = self._counterpart_partner(partner_override) or (
                    aml_lines[-1]["aml"].partner_id if aml_lines else env["res.partner"])
                if not partner:
                    raise UserError(env._("Set a partner on the transaction to keep the difference open."))
                lines.append({"kind": "partner", "vals": self._partner_account_vals(partner, diff_ac, diff_bal)})
            elif choice["type"] == "partial":
                if (diff_ac > 0) == (self.target_ac > 0) or not aml_lines:
                    # Transaction larger than the selection: the rest stays in the suspense account.
                    keep_suspense = (diff_ac, diff_bal)
                else:
                    # Selection larger than the transaction: leave the rest open on the last item (BR-BK-04).
                    last = aml_lines[-1]["vals"]
                    if (last["amount_currency"] - diff_ac > 0) != (last["amount_currency"] > 0) and not \
                            self._is_zero(last["amount_currency"] - diff_ac):
                        raise UserError(env._("The difference is larger than the last selected item. "
                                              "Unselect some items or choose another option."))
                    last["amount_currency"] = self.currency.round(last["amount_currency"] + diff_ac)
                    last["balance"] = self.company_currency.round(last["balance"] + diff_bal)

        if keep_suspense:
            # The remainder stays in the suspense account (Community: at most one such item).
            lines.append({"kind": "suspense", "vals": {
                "name": self.st_line.payment_ref,
                "account_id": self.journal.suspense_account_id.id,
                "partner_id": self.st_line.partner_id.id,
                "currency_id": self.currency.id,
                "amount_currency": keep_suspense[0],
                "balance": self.company_currency.round(
                    self.target_bal - sum(line["vals"]["balance"] for line in lines)),
            }})
        else:
            # Rounding in company currency only (transaction fully covered): on the last open item,
            # so that Community books it as an exchange difference; otherwise on the last item.
            final_ac, final_bal = remainder()
            if self._is_zero(final_ac) and not self.company_currency.is_zero(final_bal) and lines:
                target = (aml_lines or lines)[-1]["vals"]
                target["balance"] = self.company_currency.round(target["balance"] + final_bal)

        selected_ac = self.currency.round(-sum(line["vals"]["amount_currency"] for line in aml_lines))
        has_tax = any(line["vals"].get("tax_ids") or line["vals"].get("tax_repartition_line_id") for line in lines)
        if partner_override is None and not self.st_line.partner_id:
            partners = amls.partner_id.commercial_partner_id
            if len(partners) == 1:
                partner_override = partners
        if partner_override and aml_lines:
            other = amls.partner_id.commercial_partner_id - partner_override.commercial_partner_id
            if other:
                warnings.append(env._("Selected items belong to different partners."))
        return {
            "lines": lines,
            "has_work": any(line["kind"] != "suspense" for line in lines),
            "amls": amls,
            "applied_model": applied_model,
            "difference": diff_ac,
            "difference_balance": diff_bal,
            "options": options,
            "choice": choice["type"] if choice and not self._is_zero(diff_ac) else False,
            "needs_choice": needs_choice,
            "partial_left": bool(keep_suspense) and not needs_choice,
            "has_tax": has_tax,
            "regex_failed": regex_failed,
            "selected": selected_ac,
            "partner": partner_override if partner_override and partner_override != self.st_line.partner_id else None,
            "warnings": warnings,
            "exchange": self._exchange_estimate(aml_lines),
        }

    def _partner_account_vals(self, partner, ac, bal):
        partner = partner.commercial_partner_id.with_company(self.company)
        account = (partner.property_account_receivable_id if self.target_ac < 0
                   else partner.property_account_payable_id)
        if not account:
            raise UserError(self.env._("%(partner)s has no receivable or payable account.", partner=partner.display_name))
        return {
            "name": self.st_line.payment_ref,
            "account_id": account.id,
            "partner_id": partner.id,
            "currency_id": self.currency.id,
            "amount_currency": ac,
            "balance": bal,
        }

    def _difference_options(self, aml_lines, diff_ac, diff_bal):
        """Ways to book the difference offered to the user (`04` §5.4.4 item 5)."""
        if self._is_zero(diff_ac):
            return {}
        options = {"write_off": {}, "partial": {}}
        transaction_larger = (diff_ac > 0) == (self.target_ac > 0)
        if transaction_larger:
            options["keep_open"] = {}
        if not aml_lines:
            options.pop("partial")
        epd = self._early_discount(aml_lines, diff_ac, diff_bal)
        if epd:
            options = {"early_discount": epd, **options}
        return options

    def _early_discount(self, aml_lines, diff_ac, diff_bal):
        """BR-BK-07: Community early payment discount lines when the payment equals the
        discounted amount (within rounding) and the date is within the discount period."""
        if not aml_lines or (diff_ac > 0) == (self.target_ac > 0):
            return None
        epd_values = []
        for line in aml_lines:
            aml = line["aml"]
            if aml.display_type != "payment_term" or not aml.move_id._is_eligible_for_early_payment_discount(
                    self.currency, self.st_line.date):
                return None
            if not self.currency.is_zero(line["vals"]["amount_currency"] + aml.amount_residual_currency):
                return None  # partial allocation: no discount
            epd_values.append({
                "aml": aml,
                "amount_currency": -aml.amount_residual_currency,
                "balance": line["vals"]["balance"],
            })
        res = self.env["account.move"]._get_invoice_counterpart_amls_for_early_payment_discount(epd_values, diff_bal)
        epd_lines = []
        for key in ("base_lines", "tax_lines", "term_lines", "exchange_lines"):
            for vals in res.get(key, []):
                vals = dict(vals)
                vals.setdefault("currency_id", self.currency.id)
                epd_lines.append(vals)
        if not epd_lines:
            return None
        total = sum(v["amount_currency"] for v in epd_lines if v.get("currency_id") == self.currency.id)
        if not self.currency.is_zero(total - diff_ac):
            return None
        percentage = sum(line["aml"].move_id.invoice_payment_term_id.discount_percentage for line in aml_lines[:1])
        return {"lines": epd_lines, "default": True, "percentage": percentage}

    def _exchange_estimate(self, aml_lines):
        """Company-currency difference Community will book as exchange difference (BR-BK-08)."""
        total = 0.0
        for line in aml_lines:
            aml = line["aml"]
            if aml.currency_id == self.company_currency or aml.currency_id != self.currency:
                continue
            if not self.currency.is_zero(line["vals"]["amount_currency"] + aml.amount_residual_currency):
                continue
            total += aml.amount_residual + line["vals"]["balance"]
        total = self.company_currency.round(total)
        return 0.0 if self.company_currency.is_zero(total) else total

    # ------------------------------------------------------------------
    # Validate
    # ------------------------------------------------------------------
    def validate(self, instructions, *, from_automatch=False, defer_reconcile=None):
        """Reconcile the transaction. Returns the plan used (see :meth:`prepare`).

        ``defer_reconcile``: a list receiving the (counterpart + open item) pairs instead of
        reconciling them now — auto-match reconciles a whole batch in one Community plan."""
        env = self.env
        st_line = self.st_line
        if not st_line.try_lock_for_update():
            raise UserError(env._("Someone else is reconciling this transaction right now. Try again in a moment."))
        st_line.invalidate_recordset(["is_reconciled", "amount_residual"])
        if st_line.is_reconciled:
            raise UserError(env._(
                "This transaction was reconciled by %(user)s at %(time)s.",
                user=st_line.move_id.write_uid.name,
                time=fields.Datetime.context_timestamp(st_line, st_line.move_id.write_date).strftime("%H:%M"),
            ))
        if st_line.move_id.review_state in ("todo", "anomaly") and from_automatch:
            raise UserError(env._("Transactions to review are not reconciled automatically."))
        if st_line.move_id.state != "posted":
            raise UserError(env._("Only posted transactions can be reconciled."))
        if st_line.move_id.inalterable_hash:
            raise UserError(env._("This transaction belongs to a secured (hashed) journal entry and cannot be changed."))
        if not self.suspense:
            raise UserError(env._("Nothing is left to reconcile on this transaction."))

        message = self.lock_message()
        if message:
            raise UserError(message)

        # Partner first: Community resynchronises the liquidity and suspense items (only safe while
        # nothing is matched yet: the resynchronisation drops the other items).
        # The partner goes on the liquidity item in the same write as the counterparts; Community
        # synchronises the transaction from it (``_synchronize_from_moves``). Only while nothing is
        # matched yet (a partner change would drop the other items).
        new_partner = None
        if not self.other:
            for ins in instructions or []:
                if ins.get("type") == "set_partner" and ins.get("partner_id") and \
                        ins["partner_id"] != st_line.partner_id.id:
                    new_partner = env["res.partner"].browse(ins["partner_id"])
            if not new_partner and not st_line.partner_id:
                amls = env["account.move.line"].browse(
                    [i["aml_id"] for i in instructions or [] if i.get("type") == "aml" and i.get("aml_id")]).exists()
                partners = amls.partner_id.commercial_partner_id
                if len(partners) == 1:
                    new_partner = partners

        plan = self.prepare(instructions)
        if plan["needs_choice"]:
            raise UserError(env._("Choose how to book the difference before validating."))
        if plan["regex_failed"]:
            raise UserError(env._("The model could not extract an amount from the label. Enter the amount."))
        if not plan["has_work"]:
            raise UserError(env._("Select open items or choose an account before validating."))
        message = self.lock_message(has_tax=plan["has_tax"])
        if message:
            raise UserError(message)

        move = st_line.move_id
        existing = move.line_ids
        if new_partner:
            for line in plan["lines"]:
                if line["kind"] == "suspense":
                    line["vals"]["partner_id"] = new_partner.id
        # The suspense item becomes the first counterpart without taxes (an update is much cheaper
        # than a delete + create on a posted entry; taxes cannot be set on a posted item).
        reuse = next((i for i, line in enumerate(plan["lines"]) if not any(
            line["vals"].get(key) for key in ("tax_ids", "tax_repartition_line_id", "tax_tag_ids"))), None)
        if reuse is None:
            commands = [Command.delete(self.suspense.id)]
        else:
            commands = [Command.update(self.suspense.id, plan["lines"][reuse]["vals"])]
        commands += [Command.create(line["vals"]) for i, line in enumerate(plan["lines"]) if i != reuse]
        if new_partner:
            commands.insert(0, Command.update(self.liquidity.id, {"partner_id": new_partner.id}))
        move.with_context(skip_readonly_check=True, force_delete=True).write({"line_ids": commands})
        new_lines = list((move.line_ids - existing).sorted("id"))
        if reuse is not None:
            new_lines.insert(reuse, self.suspense)
        created = env["account.move.line"].concat(*new_lines)
        if len(created) != len(plan["lines"]):
            raise UserError(env._("The journal entry of this transaction could not be updated."))
        pairs = [created[i] + line["aml"] for i, line in enumerate(plan["lines"]) if line["kind"] == "aml"]
        if pairs and defer_reconcile is not None:
            defer_reconcile.append((st_line, pairs))
        elif pairs:
            env["account.move.line"]._reconcile_plan(pairs)

        model = plan["applied_model"]
        if model and model.next_activity_type_id:
            move.activity_schedule(activity_type_id=model.next_activity_type_id.id, user_id=env.user.id)
        env["ledgerline.match.suggestion"].sudo().search([("st_line_id", "=", st_line.id)]).unlink()  # sudo: technical cache
        return plan

    def undo(self):
        """Undo with the Community action (BR-BK-09), after the lock-date check (BR-LK-06)."""
        message = self.lock_message(has_tax=bool(self.st_line.line_ids.tax_ids))
        if message:
            raise UserError(message)
        if self.st_line.move_id.inalterable_hash:
            raise UserError(self.env._("This transaction belongs to a secured (hashed) journal entry and cannot be changed."))
        self.st_line.action_undo_reconciliation()

    # ------------------------------------------------------------------
    # Preview for the workspace
    # ------------------------------------------------------------------
    def preview(self, instructions):
        plan = self.prepare(instructions)
        env = self.env
        rows = []
        accounts = env["account.account"].browse({line["vals"]["account_id"] for line in plan["lines"]})
        account_names = {a.id: a.display_name for a in accounts}
        for aml in self.liquidity + self.other:
            rows.append(self._preview_row(aml.account_id.display_name, aml.name, aml.balance, aml.partner_id.display_name))
        for line in plan["lines"]:
            vals = line["vals"]
            partner = env["res.partner"].browse(vals.get("partner_id") or []).display_name
            label = vals.get("name") or ""
            if line["kind"] == "aml":
                label = f"{line['aml'].move_id.display_name}"
            rows.append(self._preview_row(account_names.get(vals["account_id"], ""), label, vals["balance"], partner))
        options = {}
        for key, value in plan["options"].items():
            options[key] = {"percentage": value.get("percentage")} if key == "early_discount" else {}
        lock = self.lock_message(has_tax=plan["has_tax"])
        return {
            "transaction": self.transaction_amount,
            "selected": plan["selected"],
            "selected_formatted": self.format_amount(plan["selected"]),
            "difference": -plan["difference"],
            "difference_formatted": self.format_amount(abs(plan["difference"])),
            "options": options,
            "choice": plan["choice"],
            "needs_choice": plan["needs_choice"],
            "partial_left": plan["partial_left"],
            "regex_failed": plan["regex_failed"],
            "exchange": plan["exchange"],
            "exchange_formatted": self.format_amount(abs(plan["exchange"]), self.company_currency) if plan["exchange"] else "",
            "exchange_journal": self.company.currency_exchange_journal_id.display_name or "",
            "lock_message": lock or "",
            "warnings": plan["warnings"],
            "rows": rows,
            "has_work": plan["has_work"],
            "can_validate": plan["has_work"] and not plan["needs_choice"] and not lock and not plan["regex_failed"],
        }

    def _preview_row(self, account, label, balance, partner):
        return {
            "account": account,
            "label": label or "",
            "partner": partner or "",
            "debit": self.format_amount(balance, self.company_currency) if balance > 0 else "",
            "credit": self.format_amount(-balance, self.company_currency) if balance < 0 else "",
        }

    def format_amount(self, amount, currency=None):
        currency = currency or self.currency
        if float_is_zero(amount, precision_rounding=currency.rounding):
            amount = 0.0
        return currency.format(amount)
