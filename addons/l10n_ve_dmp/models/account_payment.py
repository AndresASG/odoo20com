from odoo import api, models


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    @api.onchange('partner_id')
    def _onchange_partner_id_vat_warning(self):
        # Venezuelan companies only (models/l10n_ve_dmp_scope.py)
        if self.partner_id and not self.partner_id._get_rif() \
                and (self.company_id or self.env.company)._l10n_ve_dmp_is_enabled():
            return {
                'warning': {
                    'title': self.env._('Cedula/RIF faltante'),
                    'message': self.env._("El contacto '%s' no tiene cedula/RIF configurado.", self.partner_id.display_name),
                },
            }
