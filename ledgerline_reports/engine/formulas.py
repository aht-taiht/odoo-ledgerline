# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Parsing of ``account.report.expression`` formulas and subformulas.

The syntax is the one validated by Community (``account/models/account_report.py``:
``ACCOUNT_CODES_ENGINE_*``, ``AGGREGATION_ENGINE_FORMULA_REGEX``, ``CROSS_REPORT_REGEX``).
The Community regular expressions are imported (not copied) so that a syntax change in
a future version is picked up automatically and caught by the l10n sweep test.
"""
from __future__ import annotations

import re

from odoo.addons.account.models.account_report import (
    ACCOUNT_CODES_ENGINE_SPLIT_REGEX,
    ACCOUNT_CODES_ENGINE_TERM_REGEX,
    CROSS_REPORT_REGEX,
)

# --------------------------------------------------------------------------- #
# account_codes
# --------------------------------------------------------------------------- #
TAG_PREFIX_RE = re.compile(r"^tag\((?P<ref>[\w.]+)\)$")


class FormulaError(Exception):
    """Raised for a formula the engine cannot evaluate (flagged on the cell)."""


def parse_account_codes(formula):
    """``"131D + 331D - 3331\\(33312)"`` -> list of term dicts.

    Each term: ``{"sign": 1|-1, "prefix": str|None, "tag": str|None,
    "excluded": tuple, "character": ""|"D"|"C"}``.
    """
    cleaned = re.sub(r"\s+", "", formula or "")
    terms = []
    for token in ACCOUNT_CODES_ENGINE_SPLIT_REGEX.split(cleaned):
        if not token:
            continue
        match = ACCOUNT_CODES_ENGINE_TERM_REGEX.match(token)
        if not match or not match["prefix"]:
            raise FormulaError(f"Invalid account codes term: {token}")
        prefix = match["prefix"]
        tag_match = TAG_PREFIX_RE.match(prefix)
        excluded = tuple(p for p in (match["excluded_prefixes"] or "").split(",") if p)
        terms.append({
            "sign": -1 if match["sign"] == "-" else 1,
            "prefix": None if tag_match else prefix,
            "tag": tag_match["ref"] if tag_match else None,
            "excluded": excluded,
            "character": match["balance_character"] or "",
        })
    return terms


def code_matches(code, term):
    """Whether an account code belongs to a (non-tag) account_codes term."""
    if not code or not code.startswith(term["prefix"]):
        return False
    return not any(code.startswith(ex) for ex in term["excluded"])


# --------------------------------------------------------------------------- #
# domain subformula
# --------------------------------------------------------------------------- #
DOMAIN_SUBFORMULAS = ("sum", "-sum", "sum_if_pos", "sum_if_neg", "count_rows")


def parse_domain_subformula(subformula):
    sub = (subformula or "").strip()
    if sub in DOMAIN_SUBFORMULAS:
        return sub
    return None


# --------------------------------------------------------------------------- #
# external
# --------------------------------------------------------------------------- #
def parse_external(formula, subformula):
    """Return ``(mode, options)``; ``mode`` is None when not supported."""
    mode = (formula or "").strip()
    if mode not in ("sum", "most_recent"):
        mode = None
    opts = {"editable": False, "rounding": None, "condition": None}
    for part in (subformula or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if part == "editable":
            opts["editable"] = True
        elif part.startswith("rounding="):
            try:
                opts["rounding"] = int(part.split("=", 1)[1])
            except ValueError:
                mode = None
        else:
            cond = parse_aggregation_subformula(part)
            if cond["kind"] in ("if_above", "if_below", "if_between"):
                opts["condition"] = cond
            else:
                mode = None
    return mode, opts


# --------------------------------------------------------------------------- #
# aggregation subformula
# --------------------------------------------------------------------------- #
_AMOUNT = r"\s*(?P<{name}cur>[A-Z]{{3}})\(\s*(?P<{name}amt>[+-]?\d+(?:\.\d+)?)\s*\)\s*"
IF_SIMPLE_RE = re.compile(r"^if_(?P<op>above|below)\(" + _AMOUNT.format(name="") + r"\)$")
IF_BETWEEN_RE = re.compile(
    r"^if_between\(" + _AMOUNT.format(name="a") + "," + _AMOUNT.format(name="b") + r"\)$"
)
IF_OTHER_RE = re.compile(
    r"^if_other_expr_(?P<op>above|below)\(\s*(?P<code>[^.\s,]+)\.(?P<label>[^\s,]+)\s*,"
    + _AMOUNT.format(name="")
    + r"\)$"
)
ROUND_RE = re.compile(r"^round\(\s*(?P<digits>[+-]?\d+)\s*(?:,\s*(?P<method>UP|DOWN|HALF-UP)\s*)?\)$")


def parse_aggregation_subformula(subformula):
    """Structured form of an aggregation subformula (inventory of `05` §3.1.4)."""
    sub = (subformula or "").strip()
    if not sub or sub == "False":
        return {"kind": "none"}
    if sub == "ignore_zero_division":
        return {"kind": "ignore_zero_division"}
    if match := CROSS_REPORT_REGEX.match(sub):
        return {
            "kind": "cross_report",
            "report": match["report"],
            "force_date_scope": bool(match["force_date_scope"]),
        }
    if match := IF_SIMPLE_RE.match(sub):
        return {"kind": f"if_{match['op']}", "currency": match["cur"], "amount": float(match["amt"])}
    if match := IF_BETWEEN_RE.match(sub):
        return {
            "kind": "if_between",
            "currency": match["acur"],
            "amount": float(match["aamt"]),
            "currency_b": match["bcur"],
            "amount_b": float(match["bamt"]),
        }
    if match := IF_OTHER_RE.match(sub):
        return {
            "kind": f"if_other_expr_{match['op']}",
            "code": match["code"],
            "label": match["label"],
            "currency": match["cur"],
            "amount": float(match["amt"]),
        }
    if match := ROUND_RE.match(sub):
        return {"kind": "round", "digits": int(match["digits"]), "method": match["method"] or "HALF-UP"}
    return {"kind": "unsupported", "raw": sub}


# --------------------------------------------------------------------------- #
# aggregation formula: tiny arithmetic parser (no eval)
# --------------------------------------------------------------------------- #
# A "word" is anything between operators/parentheses/spaces; it is either a number
# (same test as Community's ``_get_aggregation_terms_details``) or ``CODE.label``.
_TOKEN_RE = re.compile(
    r"\s*(?:(?P<op>[-+*/()])|(?P<word>(?:\d+(?:\.\d*)?|\.\d+)[eE][+-]?\d+(?![^()\s*/+\-])|[^()\s*/+\-]+))"
)
_NUMBER_RE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def tokenize(formula):
    tokens = []
    pos = 0
    text = formula.strip()
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if not match or match.end() == pos:
            raise FormulaError(f"Invalid aggregation formula: {formula}")
        pos = match.end()
        if match["op"] is not None:
            tokens.append(("op", match["op"]))
            continue
        word = match["word"]
        if _NUMBER_RE.match(word):
            tokens.append(("num", float(word)))
        elif "." in word:
            code, label = word.split(".", 1)
            if not code or not label:
                raise FormulaError(f"Invalid term {word!r} in {formula}")
            tokens.append(("term", (code, label)))
        else:
            raise FormulaError(f"Invalid term {word!r} in {formula}")
    return tokens


def formula_terms(formula):
    """Set of ``(code, label)`` referenced by an aggregation formula."""
    if formula.strip() == "sum_children":
        return set()
    return {value for kind, value in tokenize(formula) if kind == "term"}


class ZeroDivision(Exception):
    pass


def evaluate(tokens, resolve):
    """Evaluate tokens; ``resolve((code, label)) -> float``.

    Division by zero raises :class:`ZeroDivision` so the caller decides about flags.
    Grammar: expr := term (('+'|'-') term)*, term := factor (('*'|'/') factor)*,
    factor := ('+'|'-') factor | num | ref | '(' expr ')'.
    """
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else (None, None)

    def take():
        nonlocal pos
        tok = tokens[pos]
        pos += 1
        return tok

    def expr():
        value = term()
        while peek() in (("op", "+"), ("op", "-")):
            _kind, op = take()
            rhs = term()
            value = value + rhs if op == "+" else value - rhs
        return value

    def term():
        value = factor()
        while peek() in (("op", "*"), ("op", "/")):
            _kind, op = take()
            rhs = factor()
            if op == "*":
                value *= rhs
            else:
                if not rhs:
                    raise ZeroDivision()
                value /= rhs
        return value

    def factor():
        kind, value = peek()
        if (kind, value) == ("op", "-"):
            take()
            return -factor()
        if (kind, value) == ("op", "+"):
            take()
            return factor()
        if kind == "num":
            take()
            return value
        if kind == "term":
            take()
            return resolve(value)
        if (kind, value) == ("op", "("):
            take()
            result = expr()
            if take() != ("op", ")"):
                raise FormulaError("Unbalanced parenthesis")
            return result
        raise FormulaError("Unexpected token")

    if not tokens:
        raise FormulaError("Empty formula")
    result = expr()
    if pos != len(tokens):
        raise FormulaError("Trailing tokens")
    return result
