# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from io import BytesIO

from .sniff import MAX_ROWS, RawTable


def parse(data, sheet_name=None):
    """Rows of the first (or chosen) sheet, read in streaming mode (``read_only``)."""
    import openpyxl

    workbook = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)
    try:
        names = workbook.sheetnames
        name = sheet_name if sheet_name in names else names[0]
        rows = []
        for row in workbook[name].iter_rows(values_only=True):
            rows.append(list(row))
            if len(rows) > MAX_ROWS + 50:
                break
        while rows and not any(cell not in (None, "") for cell in rows[-1]):
            rows.pop()
        return RawTable(kind="xlsx", rows=rows, sheet_name=name, sheet_names=names)
    finally:
        workbook.close()
