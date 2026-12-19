# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
"""Bank file parsers: ``parse(data, **options) -> RawTable``. OFX / CAMT.053 / QIF come in v1.1."""
import zipfile
from io import BytesIO

from . import csv_parser, sniff, xlsx_parser


def file_kind(data, filename=""):
    name = (filename or "").lower()
    if data[:4] == b"PK\x03\x04" or name.endswith((".xlsx", ".xlsm")):
        try:
            zipfile.ZipFile(BytesIO(data))
            return "xlsx"
        except zipfile.BadZipFile:
            return "unknown" if name.endswith((".xlsx", ".xlsm")) else "csv"
    if name.endswith(".xls"):
        return "xls"
    return "csv"


def read_table(data, filename="", *, encoding=None, delimiter=None, sheet_name=None):
    kind = file_kind(data, filename)
    if kind == "xlsx":
        return xlsx_parser.parse(data, sheet_name=sheet_name)
    if kind == "csv":
        return csv_parser.parse(data, encoding=encoding, delimiter=delimiter)
    raise ValueError(kind)


__all__ = ["csv_parser", "file_kind", "read_table", "sniff", "xlsx_parser"]
