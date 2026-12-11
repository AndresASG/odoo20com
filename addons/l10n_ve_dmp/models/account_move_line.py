from odoo import api, fields, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    islr_concept_id = fields.Many2one(
        'account.wh.islr.concept', string='Concepto ISLR',
        compute='_compute_islr_concept_id', store=True, readonly=False, precompute=True,
    )

    @api.depends('product_id', 'company_id')
    def _compute_islr_concept_id(self):
        # The ISLR concept of the product, on the lines of the Venezuelan companies only
        for line in self:
            line.islr_concept_id = (
                line.company_id._l10n_ve_dmp_is_enabled() and line.product_id.product_tmpl_id.islr_concept_id
            )
