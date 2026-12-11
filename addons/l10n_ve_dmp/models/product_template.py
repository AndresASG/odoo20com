from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    islr_concept_id = fields.Many2one(
        'account.wh.islr.concept', string='Concepto ISLR',
        help='Concepto de retención de ISLR que se propone en las líneas de factura de este producto.',
    )
