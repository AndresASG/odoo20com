# coding: utf-8
from odoo import fields, models, api


class AccountWhMunicipalRates(models.Model):
    _name = 'account.wh.municipal.rates'
    _description = 'Conceptos de retención municipal'
    _rec_name = 'code'

    code = fields.Char('Código', required=True)
    name = fields.Char(string='Nombre', required=True)
    description = fields.Text('Descripción')
    rate = fields.Float('Alícuota %', required=True)
    ordenanza = fields.Char('Ordenanza', )
    company_id = fields.Many2one('res.company', string='Compañía', required=True, default=lambda self: self.env.company)

    @api.depends('code', 'name', 'ordenanza')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = f"({rec.code} {rec.ordenanza or ''}) {rec.name}"

    
