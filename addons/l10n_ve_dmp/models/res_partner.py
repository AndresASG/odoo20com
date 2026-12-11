from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import SQL
from odoo.tools.partner_identifiers import is_identifier_void

from ..tools.partner_identifiers import (
    COMPANY_RIF_LETTERS, PASSPORT, RIF_RE, UNTYPED_CEDULA_RE, VE_ADDITIONAL_IDENTIFIERS_METADATA, VE_CI,
    compact_identification, ve_ci_validate,
)
from .l10n_ve_dmp_scope import l10n_ve_dmp_active

# Customers withhold from the company: an asset (tax credit). The company withholds
# from its vendors: a liability with the tax office.
SALE_WH_ACCOUNT_TYPE = 'asset_current'
PURCHASE_WH_ACCOUNT_TYPE = 'liability_current'
WH_ACCOUNT_TYPES = {
    'iva_sale_account_id': SALE_WH_ACCOUNT_TYPE,
    'iva_purchase_account_id': PURCHASE_WH_ACCOUNT_TYPE,
    'islr_sale_account_id': SALE_WH_ACCOUNT_TYPE,
    'islr_purchase_account_id': PURCHASE_WH_ACCOUNT_TYPE,
}

# Condición ISLR of a contact (res.partner.islr_person_type, Decreto 1.808): the rates of account.wh.islr.rates
ISLR_PERSON_TYPES = [
    ('pnre', 'PNRE - Persona Natural Residente'),
    ('pnnr', 'PNNR - Persona Natural No Residente'),
    ('pjdo', 'PJDO - Persona Jurídica Domiciliada'),
    ('pjnd', 'PJND - Persona Jurídica No Domiciliada'),
]
# {is_company: conditions it may have}, {is_company: proposed condition}
ISLR_PERSON_TYPES_OF = {False: ('pnre', 'pnnr'), True: ('pjdo', 'pjnd')}
ISLR_DEFAULT_PERSON_TYPE = {False: 'pnre', True: 'pjdo'}
# Same residence when a contact changes between natural person and legal entity
ISLR_COUNTERPART_TYPE = {'pnre': 'pjdo', 'pjdo': 'pnre', 'pnnr': 'pjnd', 'pjnd': 'pnnr'}

# Withholding data of the contact that each company sets on its own (Retenciones tab). What the contact is (person
# type, taxpayer type, fiscal year, RIF, address) is the same for every company; the municipal concepts belong to a
# company already. The withholding accounts are company dependent too, and a branch uses the ones of its parent.
COMPANY_WITHHOLDING_FIELDS = (
    'wh_iva_agent', 'wh_iva_rate', 'islr_withholding_agent', 'agente_retencion_mun', 'licencia_municipal', 'porc_reten_muni',
)


class ResPartner(models.Model):
    _inherit = 'res.partner'

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        """Contact form of a company with the Venezuelan package (the view cache is kept per kind of company,
        models/l10n_ve_dmp_scope.py): the country, an identification (the RIF, or another identifier such as
        the identity card of a person) and, for a company, the state are required, as the receipts, the books and
        the SENIAT files print them."""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form' and l10n_ve_dmp_active(self.env) \
                and view == self.env.ref('base.view_partner_form', raise_if_not_found=False):
            for node in arch.xpath("//field[@name='vat']")[:1]:
                node.set('required', 'not additional_identifiers')
                node.set('placeholder', 'J123456784 / V123456781')
            for node in arch.xpath("//field[@name='country_id']")[:1]:
                node.set('required', '1')
            for node in arch.xpath("//field[@name='state_id']")[:1]:
                node.set('required', 'is_company')
        return arch, view

    def _l10n_ve_dmp_applies(self):
        """The rules of the localization on the contact: those of its company, or of the company in use for a
        contact shared by every company."""
        self.ensure_one()
        return (self.company_id or self.env.company)._l10n_ve_dmp_is_enabled()

    @api.model
    def _l10n_ve_dmp_normalize_vat(self, vals):
        if vals.get('vat') and (self.env['res.company'].browse(vals.get('company_id')) or self.env.company)._l10n_ve_dmp_is_enabled():
            vals['vat'] = vals['vat'].strip().upper()
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._l10n_ve_dmp_normalize_vat(dict(vals)) for vals in vals_list])

    def write(self, vals):
        return super().write(self._l10n_ve_dmp_normalize_vat(dict(vals)))

    @api.constrains('vat', 'additional_identifiers')
    def _check_unique_vat(self):
        """A RIF or identity card belongs to one commercial partner. Its contacts and addresses share its
        number (vat is a commercial field, copied to them), and so do the branches of a company (child
        companies keep the RIF of their root company). '/' means no tax id and can repeat. Only for the
        Venezuelan companies (_l10n_ve_dmp_applies)."""
        companies_by_partner = {}
        for partner in self.filtered(lambda partner: partner._l10n_ve_dmp_applies()):
            vat = (partner.vat or '').strip()
            if not is_identifier_void(vat):
                domain = [('vat', '=', vat)]
            elif cedula := partner._get_additional_identifier(VE_CI):
                # additional_identifiers is a JSON column that the ORM does not search by key
                vat = cedula
                self.flush_model(['additional_identifiers'])
                self.env.cr.execute(SQL(
                    "SELECT id FROM res_partner WHERE additional_identifiers ->> %s = %s", VE_CI, cedula,
                ))
                domain = [('id', 'in', [partner_id for partner_id, in self.env.cr.fetchall()])]
            else:
                continue
            duplicates = self.with_context(active_test=False).search([
                *domain,
                ('id', '!=', partner.id),
                ('commercial_partner_id', '!=', partner.commercial_partner_id.id),
            ])
            if duplicates:
                commercial_partners = (duplicates | partner).commercial_partner_id
                missing = commercial_partners.filtered(lambda p: p.id not in companies_by_partner)
                if missing:
                    companies = self.env['res.company'].sudo().with_context(active_test=False).search(
                        [('partner_id', 'in', missing.ids)])
                    companies_by_partner.update(dict.fromkeys(missing.ids, False))
                    companies_by_partner.update({company.partner_id.id: company for company in companies})
                company = companies_by_partner[partner.commercial_partner_id.id]
                if company:
                    duplicates = duplicates.filtered(lambda d: not (
                        companies_by_partner[d.commercial_partner_id.id]
                        and companies_by_partner[d.commercial_partner_id.id].root_id == company.root_id
                    ))
            duplicate = duplicates[:1]
            if duplicate:
                raise ValidationError(
                    _("La cedula/RIF '%s' ya esta asignada al contacto '%s'.", vat, duplicate.display_name)
                )

    # ------------------------------------------------------------------
    # Identification: the RIF in vat (core VE_RIF, check_vat_ve), the identity card in additional_identifiers
    # (VE_CI, tools/partner_identifiers.py)
    # ------------------------------------------------------------------

    @api.model
    def format_vat_ve(self, vat):
        """The core stores the RIF as returned here, before checking it with check_vat_ve: without
        separators, however it was typed (J-12345678-4, V-12.345.678-1 or v 123456781)."""
        return compact_identification(vat)

    @api.model
    def _run_vat_checks(self, country, vat, partner_name='', validation='error'):
        """In a company with the Venezuelan package the tax id of a Venezuelan partner is not validated: the RIF,
        identity card or passport is stored as typed, in capitals and without separators (format_vat_ve), with
        its letter (J, V, E, G, C, P) as written. The check digit of the RIF (check_vat_ve) is not required.
        'setnull' is left to the core: it is the cross-border check of foreign numbers against the country of
        the company, which must keep failing for numbers that are not Venezuelan."""
        if validation != 'setnull' and country and country.code == 'VE' and vat and not is_identifier_void(vat) \
                and self.env.company._l10n_ve_dmp_is_enabled():
            return self.format_vat_ve(vat), 'VE'
        return super()._run_vat_checks(country, vat, partner_name=partner_name, validation=validation)

    @api.model
    def _get_all_additional_identifiers_metadata(self):
        metadata = super()._get_all_additional_identifiers_metadata()
        metadata.update(VE_ADDITIONAL_IDENTIFIERS_METADATA)
        # Foreigners without a Venezuelan document are identified by their passport
        if PASSPORT in metadata and metadata[PASSPORT].get('countries'):
            metadata[PASSPORT] = {**metadata[PASSPORT], 'countries': [*metadata[PASSPORT]['countries'], 'VE']}
        return metadata

    @api.model
    def _get_portal_additional_identifiers_whitelist(self, company=None, country=None):
        whitelist = super()._get_portal_additional_identifiers_whitelist(company=company, country=country)
        if company and company.account_fiscal_country_id.code == 'VE':
            whitelist |= {VE_CI, PASSPORT}
        return whitelist

    def _l10n_ve_move_identity_card_from_vat(self, venezuela):
        """An identity card typed in the tax id (point of sale, portal, imports, a person typed in the form):
        it has no check digit, so it is not a RIF and check_vat_ve would refuse it. On a Venezuelan commercial
        partner it moves to its identifier VE_CI. This also happens in the form as soon as it is typed.
        The tax id is emptied first: a partner cannot have an identifier of a person and a tax id together
        (account: _check_identifier_combination)."""
        for partner in self:
            number = compact_identification(partner.vat)
            if partner.parent_id or partner.country_id != venezuela or not UNTYPED_CEDULA_RE.fullmatch(number):
                continue
            partner.update({
                'vat': False,
                'additional_identifiers': {**(partner.additional_identifiers or {}), VE_CI: ve_ci_validate(number)},
            })

    def _l10n_ve_correct_rif_letter(self, venezuela):
        """A RIF typed with the letter V, the one a person has, whose check digit does not fit V but fits the
        letter of a legal entity (J, G or C) is that entity's RIF: the letter is set to the one the check digit
        gives, so that the number is typed as it is written on the document."""
        for partner in self:
            number = compact_identification(partner.vat)
            if partner.parent_id or partner.country_id != venezuela or not RIF_RE.fullmatch(number) \
                    or number[0] != 'V' or self.check_vat_ve(number):
                continue
            for letter in COMPANY_RIF_LETTERS:
                if self.check_vat_ve(letter + number[1:]):
                    partner.vat = letter + number[1:]
                    break

    def _check_vat(self, validation='error'):
        """The tax id of a Venezuelan partner is stored as typed, without validation (_run_vat_checks). An
        identity card typed in the tax id moves to VE_CI first, and a whole RIF is Venezuelan wherever the
        partner lives: it is taken as Venezuelan when the partner has no country, and accepted when it is a valid
        RIF of a partner abroad (otherwise the check of its country applies)."""
        venezuela = self.env.ref('base.ve', raise_if_not_found=False)
        if not venezuela:
            return super()._check_vat(validation=validation)
        self.filtered('vat')._l10n_ve_move_identity_card_from_vat(venezuela)
        self.filtered('vat')._l10n_ve_correct_rif_letter(venezuela)

        def is_foreign_rif(partner):
            number = compact_identification(partner.vat)
            country = partner.commercial_partner_id.country_id
            return RIF_RE.fullmatch(number) and country != venezuela and (not country or self.check_vat_ve(number))

        foreign_rif = self.filtered(lambda p: p.vat and is_foreign_rif(p))
        for partner in foreign_rif:
            vat, _country_code = self._run_vat_checks(
                venezuela, partner.vat, partner_name=partner.name, validation=validation)
            if vat != partner.vat:
                partner.vat = vat
        return super(ResPartner, self - foreign_rif)._check_vat(validation=validation)

    @api.depends('vat', 'country_id')
    def _compute_is_company(self):
        """A RIF tells what the partner is: J (companies), G (government) and C (communal councils) are legal
        entities, V, E and P natural persons, who may have a RIF too. A partner with only an identity card has no
        tax id: a person, as the core decides."""
        venezuelan = self.filtered(lambda p: (
            p.commercial_partner_id == p and RIF_RE.fullmatch(compact_identification(p.vat))
            and (p.country_code == 'VE' or self.check_vat_ve(compact_identification(p.vat)))
        ))
        for partner in venezuelan:
            partner.is_company = compact_identification(partner.vat)[0] in COMPANY_RIF_LETTERS
        super(ResPartner, self - venezuelan)._compute_is_company()

    # Condición Jurídica y Residencia Fiscal (ISLR - Decreto 1808): one field, chosen by the user in the contact form.
    # It is only proposed (a new contact, or a contact that changes between natural person and legal entity), see
    # _compute_islr_person_type_default.
    islr_person_type = fields.Selection(
        selection=ISLR_PERSON_TYPES,
        string='Condición ISLR',
        compute='_compute_islr_person_type_default', store=True, readonly=False,
        help='Condición jurídica y residencia fiscal (Decreto 1.808) con la que se busca la tarifa de retención '
             'de ISLR del contacto:\n'
             'PNRE / PNNR: persona natural residente / no residente.\n'
             'PJDO / PJND: persona jurídica domiciliada / no domiciliada.')

    filter_partner = fields.Selection(
        [("customer", "Cliente"), ("supplier", "Proveedor"), ("contact", "Contacto")],
        string='Tipo de contacto', default='contact',
        help="Cliente: solo se ofrece en ventas y facturas de cliente.\n"
             "Proveedor: solo se ofrece en compras y facturas de proveedor.\n"
             "Contacto: se ofrece en ambos.",
    )

    # IVA
    wh_iva_agent = fields.Boolean(
        'Agente de retención', company_dependent=True,
        help="Indique si el contacto es agente de retención de IVA para la compañía en uso. Al marcarlo debe "
             "indicar el % de retención de IVA.")

    # Without a rate, purchases withhold the general 75 %
    wh_iva_rate = fields.Selection([
        ('75', '75 %'),
        ('100', '100 %')],
        string='% Retención de IVA', company_dependent=True,
        help="Proveedor: % del IVA que la compañía le retiene (75 % general; 100 % en los casos del art. 5 "
             "de la Providencia SNAT/2025/000054; vacío = 75 %). Cliente agente de retención: % que el "
             "cliente le retiene a la compañía. Obligatorio para los agentes de retención.")

    # Withholding accounts: without one, the receipt uses the account of the company settings
    iva_sale_account_id = fields.Many2one(
        'account.account', string='Cuenta Retención IVA Ventas',
        company_dependent=True, check_company=True,
        domain=[('account_type', '=', SALE_WH_ACCOUNT_TYPE)],
        help="IVA que el cliente le retiene a la compañía (activo circulante).")
    iva_purchase_account_id = fields.Many2one(
        'account.account', string='Cuenta Retención IVA Proveedores',
        company_dependent=True, check_company=True,
        domain=[('account_type', '=', PURCHASE_WH_ACCOUNT_TYPE)],
        help="IVA que la compañía le retiene al proveedor (pasivo circulante).")

    # ISLR
    # True for every company unless one says otherwise (ir.default, data/res_partner_data.xml)
    islr_withholding_agent = fields.Boolean(
        '¿Agente de retención de ingresos?', default=True, company_dependent=True,
        help="Compañía: practica retenciones de ISLR a sus proveedores. Cliente: le retiene ISLR a la compañía.")

    islr_sale_account_id = fields.Many2one(
        'account.account', string='Cuenta Retención ISLR Ventas',
        company_dependent=True, check_company=True,
        domain=[('account_type', '=', SALE_WH_ACCOUNT_TYPE)],
        help="ISLR que el cliente le retiene a la compañía (activo circulante).")
    islr_purchase_account_id = fields.Many2one(
        'account.account', string='Cuenta Retención ISLR Proveedores',
        company_dependent=True, check_company=True,
        domain=[('account_type', '=', PURCHASE_WH_ACCOUNT_TYPE)],
        help="ISLR que la compañía le retiene al proveedor (pasivo circulante).")
    # Tarifa N° 2 accumulates in the fiscal year of the beneficiary (Reglamento de la Ley de ISLR, art. 148):
    # the calendar year unless the non domiciled company states another one
    islr_fiscalyear_start_month = fields.Selection(
        [(str(month), name) for month, name in enumerate((
            'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto',
            'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'), start=1)],
        string='Inicio del ejercicio fiscal (ISLR)', default='1',
        help='Personas jurídicas no domiciliadas: mes en que empieza su ejercicio fiscal. La retención con '
             'Tarifa N° 2 acumula lo pagado en ese ejercicio (año calendario si no lo informan).')

    # MUNICIPALITY
    agente_retencion_mun = fields.Boolean(
        '¿Es Agente de Retención Municipal?', company_dependent=True,
        help='Cliente: le retiene impuesto municipal a la compañía. Las retenciones a proveedores se activan en la compañía (pestaña Localización Venezuela).')
    licencia_municipal = fields.Char('Licencia Municipal', company_dependent=True)
    municipal_rate_id = fields.Many2many('account.wh.municipal.rates', string='Conceptos de retención municipal')
    porc_reten_muni = fields.Float('Porcentaje de Retención Municipal', digits='Account', default=0.0, company_dependent=True)

    # Per company, as the other withholding accounts of the contact
    muni_account = fields.Many2one(
        "account.account", string="Municipality Account", company_dependent=True, check_company=True,
        help="Municipal tax withheld from or by this contact, in the company in use. Without one, the receipt "
             "uses the account of the company.")


    # Tipo de Contribuyente (IVA / SENIAT)
    contribuyente_seniat = fields.Selection([
        ('especial', 'SPE - Sujeto Pasivo Especial (Contribuyente Especial)'),
        ('ordinario', 'CO - Contribuyente Ordinario'),
        ('formal', 'CF - Contribuyente Formal'),
        ('ocasional', 'OC - Contribuyente Ocasional'),
        ('no_contribuyente', 'PNC - Persona No Contribuyente (Consumidor Final)'),
    ], string="Tipo de Contribuyente", default='ordinario')

    municipality_id = fields.Many2one('res.country.state.municipality', string='Municipio')
    parish_id = fields.Many2one('res.country.state.municipality.parish', 'Parroquia')

    @api.model
    def _l10n_ve_copy_company_values(self, parent, branch):
        """A new branch starts with the withholding data its parent company has for every contact, as it takes its
        settings (res.company.create); it changes them afterwards."""
        self.flush_model(COMPANY_WITHHOLDING_FIELDS)
        for field_name in COMPANY_WITHHOLDING_FIELDS:
            self.env.cr.execute(SQL(
                "UPDATE res_partner SET %(column)s = %(column)s || jsonb_build_object(%(branch)s, %(column)s -> %(parent)s)"
                " WHERE %(column)s ? %(parent)s",
                column=SQL.identifier(field_name), branch=str(branch.id), parent=str(parent.id),
            ))
        self.invalidate_model(COMPANY_WITHHOLDING_FIELDS)

    @api.constrains('wh_iva_agent', 'wh_iva_rate')
    def _check_wh_iva_rate(self):
        for partner in self:
            if partner.wh_iva_agent and not partner.wh_iva_rate:
                raise ValidationError(
                    _("Indique el %% de retención de IVA del agente de retención '%s'.", partner.display_name)
                )

    @api.constrains(*WH_ACCOUNT_TYPES)
    def _check_wh_account_type(self):
        account_types = dict(self.env['account.account']._fields['account_type']._description_selection(self.env))
        for partner in self:
            for field_name, account_type in WH_ACCOUNT_TYPES.items():
                account = partner[field_name]
                if account and account.account_type != account_type:
                    raise ValidationError(
                        _("La cuenta '%(account)s' no puede usarse como %(field)s: debe ser de tipo %(type)s.",
                          account=account.display_name,
                          field=self._fields[field_name]._description_string(self.env),
                          type=account_types[account_type])
                    )

    def _get_rif(self):
        """Identification as receipts, books and SENIAT files print it, without separators: the RIF (its own, or
        the one of its commercial partner), otherwise the identity card with its letter (J123456789, V12345678) or
        the passport of the commercial partner. Identifiers of persons are not copied to their contacts."""
        self.ensure_one()
        if not is_identifier_void(self.vat):
            return compact_identification(self.vat)
        partner = self.commercial_partner_id
        if not is_identifier_void(partner.vat):
            return compact_identification(partner.vat)
        return compact_identification(
            partner._get_additional_identifier(VE_CI) or partner._get_additional_identifier(PASSPORT) or '')

    def _get_fiscal_address(self):
        self.ensure_one()
        return ', '.join(filter(None, [
            self.street, self.street2, self.parish_id.name, self.municipality_id.name,
            self.city, self.state_id.name, self.zip,
        ]))

    @api.depends('is_company')
    def _compute_islr_person_type_default(self):
        """The user chooses the condition; this only proposes one where there is none or where it no longer fits:
        a new contact gets PJDO (legal entity) or PNRE (natural person), and a contact that changes between
        natural person and legal entity keeps its residence (PNRE <-> PJDO, PNNR <-> PJND). A condition that fits
        what the contact is, or one written together with the change, is kept."""
        for partner in self:
            current = partner.islr_person_type
            if current in ISLR_PERSON_TYPES_OF[partner.is_company]:
                continue
            partner.islr_person_type = ISLR_COUNTERPART_TYPE.get(current) or ISLR_DEFAULT_PERSON_TYPE[partner.is_company]

    @api.constrains('islr_person_type')
    def _check_islr_person_type(self):
        """A legal entity (RIF J, G or C) is PJDO or PJND, a natural person PNRE or PNNR: the ISLR rate and the
        SENIAT files depend on it. Only for the Venezuelan companies (_l10n_ve_dmp_applies)."""
        labels = dict(self._fields['islr_person_type']._description_selection(self.env))
        for partner in self:
            if partner.islr_person_type and partner.commercial_partner_id == partner \
                    and partner.islr_person_type not in ISLR_PERSON_TYPES_OF[partner.is_company] \
                    and partner._l10n_ve_dmp_applies():
                raise ValidationError(_(
                    "La condición ISLR '%(type)s' no corresponde a %(kind)s '%(partner)s'.",
                    type=labels[partner.islr_person_type],
                    kind=_('la persona jurídica') if partner.is_company else _('la persona natural'),
                    partner=partner.display_name,
                ))

    @api.model
    def _commercial_fields(self):
        # Addresses and people of a company follow its classification
        return super()._commercial_fields() + ['filter_partner']

    @api.model
    def _address_fields(self):
        address_fields = set(super(ResPartner, self)._address_fields())
        address_fields.add('municipality_id')
        address_fields.add('parish_id')
        return list(address_fields)
