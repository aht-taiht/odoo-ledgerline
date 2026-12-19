# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class VatDeclaration(models.Model):
    _name = 'l10n_vn_tax_compliance.vat_declaration'
    _description = 'VAT Declaration with GDT XML Export'

    name = fields.Char('Declaration number', required=True)
    period = fields.Char('Tax period', required=True)  # MM/YYYY
    company_id = fields.Many2one('res.company', string='Company', required=True, default=lambda self: self.env.company)
    line_ids = fields.One2many('l10n_vn_tax_compliance.vat_declaration_line', 'declaration_id', string='Lines')
    xml_file = fields.Binary('GDT XML file', readonly=True, attachment=False)
    xml_filename = fields.Char('XML file name', readonly=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('exported', 'Exported'),
    ], default='draft')

    def action_export_gdt_xml(self):
        """The eTax XML (01/GTGT) is not implemented yet: say so rather than export an empty file."""
        raise UserError(_("The eTax XML export of the VAT declaration is not supported yet."))


class VatDeclarationLine(models.Model):
    _name = 'l10n_vn_tax_compliance.vat_declaration_line'
    _description = 'VAT Declaration Line'

    declaration_id = fields.Many2one('l10n_vn_tax_compliance.vat_declaration', string='Declaration', required=True)
    product_name = fields.Char('Product or service')
    quantity = fields.Float('Quantity')
    unit_price = fields.Float('Unit price')
    total_amount = fields.Float('Total amount')
    vat_rate = fields.Selection([
        ('0', '0%'),
        ('5', '5%'),
        ('8', '8%'),
        ('10', '10%'),
    ], string='VAT rate', default='10')
    vat_amount = fields.Float('VAT amount', compute='_compute_vat', store=True)
    company_id = fields.Many2one('res.company', related='declaration_id.company_id', string='Company')

    @api.depends('total_amount', 'vat_rate')
    def _compute_vat(self):
        for line in self:
            # Keep the sign: a negative line (adjustment, credit) lowers the VAT.
            line.vat_amount = line.total_amount * float(line.vat_rate) / 100
