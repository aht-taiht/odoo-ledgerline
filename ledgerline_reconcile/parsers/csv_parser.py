# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import csv
import io

from .sniff import RawTable

ENCODINGS = ("utf-8-sig", "utf-8", "cp1258", "cp1252")
DELIMITERS = ",;\t|"


def decode(data, encoding=None):
    """Text and encoding: the given one, else UTF-8 (with/without BOM), Windows-1258, Windows-1252."""
    if encoding:
        return data.decode(encoding, errors="replace"), encoding
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for candidate in ENCODINGS[1:]:
        try:
            return data.decode(candidate), candidate
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace"), "cp1252"


def sniff_delimiter(text):
    sample = "\n".join(text.splitlines()[:50])
    try:
        return csv.Sniffer().sniff(sample, delimiters=DELIMITERS).delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in DELIMITERS}
        return max(counts, key=counts.get) if any(counts.values()) else ","


def parse(data, encoding=None, delimiter=None):
    text, encoding = decode(data, encoding)
    delimiter = delimiter or sniff_delimiter(text)
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    return RawTable(kind="csv", rows=rows, encoding=encoding, delimiter=delimiter)
