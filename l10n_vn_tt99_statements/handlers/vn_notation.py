# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Notation of the Vietnam formulas used by the ``vn_balance`` engine.

``N(x)`` debit balance and ``C(x)`` credit balance (shown positive) of each account starting with ``x``;
``S(x)`` net balance; ``ND(x)`` / ``CD(x)`` debit / credit balance of each *partner* (balances of the accounts
starting with ``x`` added per partner, `03` BR-VN-02/03); ``PSN(x)`` / ``PSC(x)`` debit / credit movement of the
period. ``x`` is a list of prefixes separated by commas, ``~`` introduces prefixes left out
(``C(333~33322,33342)``).
"""
import re

TERM_RE = re.compile(r"\s*([+-]?)\s*(ND|CD|PSN|PSC|N|C|S)\(([^)]*)\)")
KINDS = ("N", "C", "S", "ND", "CD", "PSN", "PSC")


class Term:
    __slots__ = ("excluded", "kind", "prefixes", "sign")

    def __init__(self, sign, kind, prefixes, excluded):
        self.sign = -1 if sign == "-" else 1
        self.kind = kind
        self.prefixes = tuple(prefixes)
        self.excluded = tuple(excluded)

    def matches(self, code):
        return bool(code) and code.startswith(self.prefixes) and not (self.excluded and code.startswith(self.excluded))


def parse_terms(text):
    """List of :class:`Term`, ``None`` when ``text`` does not follow the notation."""
    text = (text or "").strip()
    terms = []
    pos = 0
    while pos < len(text):
        match = TERM_RE.match(text, pos)
        if not match:
            return None
        prefixes, _sep, excluded = match.group(3).partition("~")
        prefixes = [p.strip() for p in prefixes.split(",") if p.strip()]
        if not prefixes:
            return None
        terms.append(Term(match.group(1), match.group(2), prefixes, [e.strip() for e in excluded.split(",") if e.strip()]))
        pos = match.end()
    return terms or None


def parse_call(formula):
    """``name(arguments)`` -> ``(name, arguments)``."""
    formula = (formula or "").strip()
    name, _sep, rest = formula.partition("(")
    return name.strip(), rest.rpartition(")")[0].strip()
