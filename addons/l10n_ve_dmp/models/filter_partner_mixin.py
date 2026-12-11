from odoo import api, fields, models


class FilterPartnerMixin(models.AbstractModel):
    """Restricts the partner of a sales or purchase document by the partner's filter_partner:
    sales documents hide vendors, purchase documents hide customers, and contacts (or partners
    not classified yet) are offered on both. The form uses partner_id_domain as domain."""
    _name = 've.filter.partner.mixin'
    _description = 'Partner filter by customer / vendor classification'

    partner_id_domain = fields.Char(compute='_compute_partner_id_domain')

    def _get_partner_filter_type(self):
        """'customer' or 'supplier' for the documents that filter their partner, False otherwise."""
        return False

    @api.depends('company_id')
    @api.depends_context('company')
    def _compute_partner_id_domain(self):
        for record in self:
            record.partner_id_domain = str(record._get_partner_domain())

    def _l10n_ve_get_missing_vat_warning(self):
        """Onchange warning of a Venezuelan document whose partner has no RIF or identity card."""
        if not (self.partner_id and not self.partner_id._get_rif()
                and (self.company_id or self.env.company)._l10n_ve_dmp_is_enabled()):
            return None
        return {
            'warning': {
                'title': self.env._('Cedula/RIF faltante'),
                'message': self.env._("El contacto '%s' no tiene cedula/RIF configurado.", self.partner_id.display_name),
            },
        }

    def _get_partner_domain(self):
        self.ensure_one()
        # The view domain replaces the one of check_company, so it is kept here
        domain = [('company_id', 'in', self.company_id.ids + [False])]
        # The classification is Venezuelan: the other companies are offered every partner
        partner_type = (self.company_id or self.env.company)._l10n_ve_dmp_is_enabled() and self._get_partner_filter_type()
        if partner_type:
            excluded = 'supplier' if partner_type == 'customer' else 'customer'
            # '!=' also keeps the partners without classification
            domain.append(('commercial_partner_id.filter_partner', '!=', excluded))
        return domain
