# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from ..parsers.sniff import DATE_FORMATS, FIELD_LABELS, check_required_columns

ENCODINGS = [("utf-8", "UTF-8"), ("utf-8-sig", "UTF-8 with BOM"), ("cp1252", "Windows-1252"), ("cp1258", "Windows-1258")]
DELIMITERS = [(",", "Comma (,)"), (";", "Semicolon (;)"), ("\t", "Tab"), ("|", "Pipe (|)")]


class LedgerlineImportMapping(models.Model):
    """Saved column mapping of a bank file format, per journal (BR-IM-02, S-08)."""

    _name = "ledgerline.import.mapping"
    _description = "Bank Statement Import Mapping"
    _order = "last_used_at desc, id desc"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    journal_id = fields.Many2one(
        "account.journal", string="Journal", check_company=True, ondelete="cascade", index=True,
        domain="[('type', 'in', ('bank', 'cash', 'credit'))]",
    )
    active = fields.Boolean(default=True)
    file_kind = fields.Selection([("csv", "CSV"), ("xlsx", "Excel (XLSX)")], string="File type", required=True, default="csv")
    encoding = fields.Selection(ENCODINGS, default="utf-8")
    delimiter = fields.Selection(DELIMITERS, default=",")
    decimal_separator = fields.Char(string="Decimal separator", size=1, default=".")
    thousands_separator = fields.Char(string="Thousands separator", size=1, default=",")
    date_format = fields.Selection(DATE_FORMATS, string="Date format", default="%Y-%m-%d")
    header_row = fields.Integer(string="Header row", default=1, help="Row number of the column titles (1 = first row).")
    skip_rows = fields.Integer(string="Rows to skip", help="Rows to ignore after the column titles.")
    sheet_name = fields.Char(string="Sheet")
    amount_mode = fields.Selection(
        [("signed", "Single amount column"), ("debit_credit", "Debit and credit columns")],
        string="Amounts", required=True, default="signed",
    )
    invert_sign = fields.Boolean(help="Use when the bank shows money out as positive amounts.")
    column_map = fields.Json(required=True, help='Column title in the file for each field, e.g. {"date": "Date"}.')
    columns_mapped = fields.Integer(compute="_compute_columns_mapped", string="Columns mapped")
    column_summary = fields.Text(compute="_compute_columns_mapped", string="Columns")
    last_used_at = fields.Datetime(string="Last used")

    _name_company_unique = models.Constraint("UNIQUE(name, company_id)", "A mapping with this name already exists.")

    @api.depends("column_map")
    def _compute_columns_mapped(self):
        labels = FIELD_LABELS(self.env)
        for mapping in self:
            column_map = mapping.column_map or {}
            mapping.columns_mapped = len([c for c in column_map.values() if c])
            mapping.column_summary = "\n".join(
                f"{labels.get(field, field)} ← {column}" for field, column in column_map.items() if column
            )

    @api.constrains("column_map", "amount_mode")
    def _check_column_map(self):
        for mapping in self:
            missing = check_required_columns(mapping.column_map or {}, mapping.amount_mode)
            if missing:
                raise ValidationError(self.env._("Map a column to %(field)s to continue.",
                                                 field=FIELD_LABELS(self.env).get(missing[0], missing[0])))
