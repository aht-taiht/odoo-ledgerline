# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Format detection and row interpretation for bank statement files (BR-IM-01..05).

Pure Python: no ORM. A parser (``csv_parser``, ``xlsx_parser``; OFX/CAMT/QIF later) turns a file
into a :class:`RawTable` (rows of cells); this module guesses the header row, the column mapping,
the date and number formats, and converts each row into a :class:`StatementRow`.
"""
import datetime
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_ROWS = 100_000

DATE_FORMATS = [
    ("%d/%m/%Y", "DD/MM/YYYY"),
    ("%m/%d/%Y", "MM/DD/YYYY"),
    ("%Y-%m-%d", "YYYY-MM-DD"),
    ("%d-%m-%Y", "DD-MM-YYYY"),
    ("%d.%m.%Y", "DD.MM.YYYY"),
]
# Two-digit years and time suffixes seen in bank exports are accepted for the same formats.
_EXTRA_DATE_SUFFIXES = ("", " %H:%M:%S", " %H:%M")

IMPORT_FIELDS = [
    "date", "label", "amount", "debit", "credit", "balance", "reference", "partner_name",
    "account_number", "currency", "amount_currency", "transaction_type", "notes",
]
NUMERIC_FIELDS = ("amount", "debit", "credit", "balance", "amount_currency")


def FIELD_LABELS(env):
    _ = env._
    return {
        "date": _("Date"),
        "label": _("Label"),
        "amount": _("Amount"),
        "debit": _("Money out (debit column)"),
        "credit": _("Money in (credit column)"),
        "balance": _("Running balance"),
        "reference": _("Reference"),
        "partner_name": _("Partner name"),
        "account_number": _("Bank account number"),
        "currency": _("Currency"),
        "amount_currency": _("Amount in currency"),
        "transaction_type": _("Transaction type"),
        "notes": _("Notes"),
    }


# Header keywords, accents removed, lower case. Order = priority (first match wins).
HEADER_KEYWORDS = [
    ("account_number", ("account number", "so tk doi ung", "so tai khoan doi ung", "tk doi ung", "iban",
                        "counterparty account", "so tk", "so tai khoan")),
    ("amount_currency", ("amount in currency", "foreign amount", "so tien nguyen te", "nguyen te")),
    ("balance", ("running balance", "balance", "so du")),
    ("debit", ("money out", "debit", "withdrawal", "paid out", "ghi no", "phat sinh no", "so tien rut")),
    ("credit", ("money in", "credit", "deposit", "paid in", "ghi co", "phat sinh co", "so tien gui")),
    ("date", ("transaction date", "posting date", "booking date", "value date", "ngay giao dich", "ngay gd",
              "ngay hach toan", "ngay", "date")),
    ("partner_name", ("counterparty", "payee", "payer", "beneficiary", "partner", "ten doi ung",
                      "ten don vi doi ung", "don vi doi ung", "doi ung", "ten khach hang")),
    ("reference", ("reference", "so tham chieu", "tham chieu", "so ct", "so chung tu", "ref")),
    ("label", ("description", "label", "details", "narrative", "particulars", "memo", "dien giai",
               "noi dung", "mo ta")),
    ("amount", ("amount", "so tien", "value")),
    ("currency", ("currency", "tien te", "loai tien", "ccy")),
    ("transaction_type", ("transaction type", "loai giao dich", "type")),
    ("notes", ("notes", "note", "ghi chu", "remark")),
]


def normalize_text(value):
    text = str(value or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip().lower()


def normalize_label(label):
    return re.sub(r"\s+", " ", str(label or "")).strip().lower()


def import_key(journal_id, date, amount, label, reference, digits=2):
    """BR-IM-04 duplicate key: journal, date, amount, normalized label, reference."""
    raw = f"{journal_id}|{date}|{round(amount or 0.0, digits):.{digits}f}|{normalize_label(label)}|{(reference or '').strip()}"
    return hashlib.sha1(raw.encode()).hexdigest()


def check_required_columns(column_map, amount_mode):
    """BR-IM-02: Date, Label and Amount, or Debit + Credit. Returns the missing field names."""
    required = ["date", "label"] + (["debit", "credit"] if amount_mode == "debit_credit" else ["amount"])
    return [f for f in required if not column_map.get(f)]


@dataclass
class RawTable:
    kind: str                       # csv / xlsx
    rows: list                      # list of lists of cells (str for CSV, typed for XLSX)
    encoding: str = False
    delimiter: str = False
    sheet_name: str = False
    sheet_names: list = field(default_factory=list)


@dataclass
class StatementRow:
    row_number: int                 # 1-based row number in the file
    date: datetime.date = None
    label: str = ""
    amount: float = 0.0
    balance: float = None
    reference: str = ""
    partner_name: str = ""
    account_number: str = ""
    currency: str = ""
    amount_currency: float = None
    transaction_type: str = ""
    notes: str = ""
    status: str = "ok"              # ok / error / skipped / duplicate
    message: str = ""
    key: str = ""


def _cell_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def detect_header(rows, max_scan=30):
    """Index of the header row: the first wide row made only of text titles."""
    scan = rows[:max_scan]
    widths = [sum(1 for c in r if _cell_text(c)) for r in scan]
    if not widths or max(widths) == 0:
        return 0
    widest = max(widths)
    for index, row in enumerate(scan):
        cells = [c for c in row if _cell_text(c)]
        if len(cells) < max(2, int(widest * 0.8)):
            continue
        if all(isinstance(c, str) and parse_number(c, ".", ",") is None and not _looks_like_date(c)
               for c in cells):
            return index
    return 0


def _looks_like_date(value):
    return bool(re.match(r"^\d{1,4}[/.\-]\d{1,2}[/.\-]\d{1,4}", str(value).strip()))


def guess_columns(headers):
    """Mapping field → header title, from the column titles (one field per column)."""
    result = {}
    used = set()
    normalized = [normalize_text(h) for h in headers]
    for field_name, keywords in HEADER_KEYWORDS:
        for keyword in keywords:
            found = None
            for index, title in enumerate(normalized):
                if index in used or not title:
                    continue
                if title == keyword or re.search(rf"(^|[^a-z0-9]){re.escape(keyword)}([^a-z0-9]|$)", title):
                    found = index
                    break
            if found is not None:
                result[field_name] = headers[found]
                used.add(found)
                break
    if "debit" in result and "credit" in result:
        result.pop("amount", None)
    return result


def detect_date_formats(values):
    """Formats that read every sample value; ambiguous when several do (03/04)."""
    samples = [v for v in values if v not in (None, "") and not isinstance(v, (datetime.date, datetime.datetime))][:300]
    if not samples:
        return [], False
    scores = {fmt: sum(parse_date(v, fmt) is not None for v in samples) for fmt, _label in DATE_FORMATS}
    best = max(scores.values())
    if best < max(1, 0.6 * len(samples)):
        return [], False
    working = [fmt for fmt, _label in DATE_FORMATS if scores[fmt] == best]
    return working, len(working) > 1


def parse_date(value, fmt):
    if value in (None, ""):
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    text = str(value).strip()
    for suffix in _EXTRA_DATE_SUFFIXES:
        try:
            return datetime.datetime.strptime(text, fmt + suffix).date()
        except ValueError:
            continue
    if "%Y" in fmt:
        try:
            return datetime.datetime.strptime(text, fmt.replace("%Y", "%y")).date()
        except ValueError:
            return None
    return None


def detect_number_format(values):
    """(decimal separator, thousands separator) from sample texts."""
    texts = [str(v).strip() for v in values if isinstance(v, str) and v.strip()][:500]
    both = [t for t in texts if "." in t and "," in t]
    if both:
        last = both[0]
        return ("," , ".") if last.rfind(",") > last.rfind(".") else (".", ",")
    dots = [t for t in texts if "." in t]
    commas = [t for t in texts if "," in t]
    if dots and not commas:
        if any(t.count(".") > 1 for t in dots) or all(re.search(r"\.\d{3}(\D|$)", t) and
                                                       not re.search(r"\.\d{1,2}$|\.\d{4,}", t) for t in dots):
            return ",", "."
        return ".", ","
    if commas and not dots:
        if any(t.count(",") > 1 for t in commas) or all(re.search(r",\d{3}(\D|$)", t) and
                                                         not re.search(r",\d{1,2}$|,\d{4,}", t) for t in commas):
            return ".", ","
        return ",", "."
    return ".", ","


def parse_number(value, decimal_sep, thousands_sep):
    """Float of a cell, or None when it is not a number. Empty → None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(" ", "").replace(" ", "")
    if not text:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.endswith("-"):
        negative, text = True, text[:-1]
    text = re.sub(r"^[^\d\-+.,]+|[^\d.,]+$", "", text)  # currency symbols / codes around the number
    if thousands_sep:
        text = text.replace(thousands_sep, "")
    if decimal_sep and decimal_sep != ".":
        text = text.replace(decimal_sep, ".")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?|[+-]?\.\d+", text):
        return None
    number = float(text)
    return -number if negative else number


@dataclass
class FileFormat:
    header_index: int = 0
    skip_rows: int = 0
    date_format: str = "%Y-%m-%d"
    decimal_separator: str = "."
    thousands_separator: str = ","
    amount_mode: str = "signed"
    invert_sign: bool = False
    column_map: dict = field(default_factory=dict)


def headers_of(table, header_index):
    if not table.rows or header_index >= len(table.rows):
        return []
    headers = []
    seen = {}
    for index, cell in enumerate(table.rows[header_index]):
        title = _cell_text(cell) or f"Column {index + 1}"
        if title in seen:
            seen[title] += 1
            title = f"{title} ({seen[title]})"
        else:
            seen[title] = 1
        headers.append(title)
    return headers


def detect_format(table):
    """Full guess (BR-IM-01): header row, columns, date and number formats."""
    fmt = FileFormat()
    fmt.header_index = detect_header(table.rows)
    headers = headers_of(table, fmt.header_index)
    fmt.column_map = guess_columns(headers)
    fmt.amount_mode = "debit_credit" if fmt.column_map.get("debit") and fmt.column_map.get("credit") else "signed"
    data = table.rows[fmt.header_index + 1:]
    col = {h: i for i, h in enumerate(headers)}
    if fmt.column_map.get("date") in col:
        index = col[fmt.column_map["date"]]
        formats, _ambiguous = detect_date_formats([r[index] if index < len(r) else None for r in data])
        if formats:
            fmt.date_format = formats[0]
    numeric_values = []
    for name in NUMERIC_FIELDS:
        if fmt.column_map.get(name) in col:
            index = col[fmt.column_map[name]]
            numeric_values += [r[index] for r in data[:500] if index < len(r)]
    fmt.decimal_separator, fmt.thousands_separator = detect_number_format(numeric_values)
    return fmt


def column_samples(table, header_index, count=3):
    headers = headers_of(table, header_index)
    samples = {h: [] for h in headers}
    for row in table.rows[header_index + 1:]:
        for index, header in enumerate(headers):
            if len(samples[header]) < count and index < len(row) and _cell_text(row[index]):
                value = row[index]
                if isinstance(value, datetime.datetime):
                    value = value.date()
                samples[header].append(_cell_text(value.isoformat() if isinstance(value, datetime.date) else value))
        if all(len(v) >= count for v in samples.values()):
            break
    return headers, samples


def interpret_rows(table, fmt, env_translate=None):
    """Yield a :class:`StatementRow` per data row (empty rows ignored)."""
    tr = env_translate or (lambda text, **kw: text % kw if kw else text)
    headers = headers_of(table, fmt.header_index)
    col = {h: i for i, h in enumerate(headers)}
    index_of = {name: col.get(title) for name, title in fmt.column_map.items() if title in col}

    def cell(row, name):
        index = index_of.get(name)
        if index is None or index >= len(row):
            return None
        return row[index]

    start = fmt.header_index + 1 + max(fmt.skip_rows or 0, 0)
    for offset, row in enumerate(table.rows[start:]):
        row_number = start + offset + 1
        if not any(_cell_text(c) for c in row):
            continue
        result = StatementRow(row_number=row_number)
        raw_date = cell(row, "date")
        result.date = parse_date(raw_date, fmt.date_format)
        result.label = _cell_text(cell(row, "label"))
        result.reference = _cell_text(cell(row, "reference"))
        result.partner_name = _cell_text(cell(row, "partner_name"))
        result.account_number = _cell_text(cell(row, "account_number"))
        result.currency = _cell_text(cell(row, "currency")).upper()
        result.transaction_type = _cell_text(cell(row, "transaction_type"))
        result.notes = _cell_text(cell(row, "notes"))
        balance = cell(row, "balance")
        result.balance = parse_number(balance, fmt.decimal_separator, fmt.thousands_separator)
        amount_currency = cell(row, "amount_currency")
        result.amount_currency = parse_number(amount_currency, fmt.decimal_separator, fmt.thousands_separator)
        amount = None
        amount_error = False
        if fmt.amount_mode == "debit_credit":
            debit_raw, credit_raw = cell(row, "debit"), cell(row, "credit")
            debit = parse_number(debit_raw, fmt.decimal_separator, fmt.thousands_separator)
            credit = parse_number(credit_raw, fmt.decimal_separator, fmt.thousands_separator)
            if (_cell_text(debit_raw) and debit is None) or (_cell_text(credit_raw) and credit is None):
                amount_error = True
            else:
                amount = abs(credit or 0.0) - abs(debit or 0.0)
        else:
            raw = cell(row, "amount")
            amount = parse_number(raw, fmt.decimal_separator, fmt.thousands_separator)
            amount_error = amount is None
        if amount is not None and fmt.invert_sign:
            amount = -amount
        if result.date is None:
            result.status = "error"
            if _cell_text(raw_date):
                value = raw_date.isoformat() if isinstance(raw_date, datetime.date) else _cell_text(raw_date)
                result.message = tr('Row %(row)s: "%(value)s" is not a valid date. Fix the file or skip this row.',
                                    row=row_number, value=value)
            else:
                result.message = tr("Row %(row)s: the date is empty. Fix the file or skip this row.", row=row_number)
        elif amount_error:
            result.status = "error"
            result.message = tr("Row %(row)s: the amount is not a number. Fix the file or skip this row.", row=row_number)
        else:
            result.amount = amount
            if not amount:
                result.status = "skipped"
                result.message = tr("Row %(row)s: amount is zero, not imported.", row=row_number)
        yield result
