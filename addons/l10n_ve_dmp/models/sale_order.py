from odoo import api, models


class SaleOrder(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 've.filter.partner.mixin']

    def _get_partner_filter_type(self):
        return 'customer'

    @api.onchange('partner_id')
    def _onchange_partner_id_vat_warning(self):
        return self._l10n_ve_get_missing_vat_warning()
