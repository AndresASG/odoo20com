# -*- coding: UTF-8 -*-
from odoo import _, models, fields, api
from odoo.exceptions import UserError, ValidationError
import re

from .l10n_ve_dmp_scope import VE_CHART_TEMPLATE
from .res_partner import PURCHASE_WH_ACCOUNT_TYPE, SALE_WH_ACCOUNT_TYPE

WH_ACCOUNT_HELP = (
    'Cuenta del asiento del comprobante de retención cuando el contacto no tiene una propia. '
    'Una sucursal sin esta cuenta usa la de su compañía principal.'
)
WH_JOURNAL_DOMAIN = [('type', '=', 'general')]

# Journals and accounts of the withholdings: of the company or of one of its parent companies
L10N_VE_COMPANY_RECORD_FIELDS = (
    'journal_vat_purchase_id', 'journal_vat_sale_id', 'journal_islr_purchase_id', 'journal_islr_sale_id',
    'journal_muni_purchase_id', 'journal_muni_sale_id',
    'account_vat_purchase_id', 'account_vat_sale_id', 'account_islr_purchase_id', 'account_islr_sale_id',
    'account_muni_purchase_id', 'account_muni_sale_id',
)
# Settings a new branch takes from its parent company; it changes them in its own form afterwards. The legal
# entity's (agent status, legal representative) and the journals and accounts come from the parent when the branch
# has none: they are not copied
L10N_VE_BRANCH_DEFAULT_FIELDS = (
    'retention_auto_iva', 'retention_auto_islr', 'aplicar_retencion_municipal', 'aplicar_sobre', 'retention_reminder',
)


class ResCompany(models.Model):
    _inherit = 'res.company'

    # The localization exists only for the companies with the Venezuelan package (models/l10n_ve_dmp_scope.py)
    l10n_ve_dmp_enabled = fields.Boolean(
        string='Venezuelan Localization', compute='_compute_l10n_ve_dmp_enabled',
        help='The Fiscal Localization package of the company (Accounting settings) is Venezuela: the fields, menus '
             'and rules of the Venezuelan localization apply to it.')

    # La compañía como agente de retención: se guarda en el contacto de la compañía principal, la persona jurídica
    # cuyo RIF comparten las sucursales (account.move._get_withholding_agent)
    l10n_ve_wh_iva_agent = fields.Boolean(
        string='Agente de retención de IVA', compute='_compute_l10n_ve_agents', inverse='_inverse_l10n_ve_wh_iva_agent',
        compute_sudo=True, recursive=True,
        help='Contribuyente especial designado agente de retención: retiene el IVA a sus proveedores. Las sucursales '
             'siguen a su compañía principal.')
    l10n_ve_islr_agent = fields.Boolean(
        string='Agente de retención de ISLR', compute='_compute_l10n_ve_agents', inverse='_inverse_l10n_ve_islr_agent',
        compute_sudo=True, recursive=True,
        help='Retiene el ISLR a sus proveedores. Las sucursales siguen a su compañía principal.')

    # La cuenta del asiento del comprobante de retención es la del contacto y, si no tiene, una de estas
    retention_auto_iva = fields.Boolean(
        string='Retención de IVA automática',
        help='Crea el comprobante de retención de IVA en borrador al publicar una factura de proveedor.')
    journal_vat_purchase_id = fields.Many2one(
        'account.journal', string="Diario Retención Iva Compra", check_company=True, domain=WH_JOURNAL_DOMAIN)
    journal_vat_sale_id = fields.Many2one(
        'account.journal', string="Diario Retención Iva Venta", check_company=True, domain=WH_JOURNAL_DOMAIN)
    account_vat_purchase_id = fields.Many2one(
        'account.account', string='Cuenta Retención IVA Compra', check_company=True,
        domain=[('account_type', '=', PURCHASE_WH_ACCOUNT_TYPE)], help=WH_ACCOUNT_HELP)
    account_vat_sale_id = fields.Many2one(
        'account.account', string='Cuenta Retención IVA Venta', check_company=True,
        domain=[('account_type', '=', SALE_WH_ACCOUNT_TYPE)], help=WH_ACCOUNT_HELP)

    # Moneda de los comprobantes de retención de IVA e ISLR: por defecto la de la compañía, o la de
    # su compañía principal en las sucursales
    retention_currency_id = fields.Many2one(
        'res.currency', string='Moneda de las Retenciones',
        compute='_compute_retention_currency_id', store=True, readonly=False, recursive=True,
        help='Moneda en que se generan los comprobantes de retención de IVA e ISLR. Los montos se '
             'convierten a la tasa con que se registró cada factura.')

    #ISLR
    retention_auto_islr = fields.Boolean(
        string='Retención de ISLR automática',
        help='Crea el comprobante de retención de ISLR en borrador al publicar una factura de proveedor con conceptos de ISLR.')
    journal_islr_purchase_id = fields.Many2one(
        'account.journal', string="Diario Retención ISLR Compra", check_company=True, domain=WH_JOURNAL_DOMAIN)
    journal_islr_sale_id = fields.Many2one(
        'account.journal', string="Diario Retención ISLR Venta", check_company=True, domain=WH_JOURNAL_DOMAIN)
    account_islr_purchase_id = fields.Many2one(
        'account.account', string='Cuenta Retención ISLR Compra', check_company=True,
        domain=[('account_type', '=', PURCHASE_WH_ACCOUNT_TYPE)], help=WH_ACCOUNT_HELP)
    account_islr_sale_id = fields.Many2one(
        'account.account', string='Cuenta Retención ISLR Venta', check_company=True,
        domain=[('account_type', '=', SALE_WH_ACCOUNT_TYPE)], help=WH_ACCOUNT_HELP)
    
    #retención municipal
    aplicar_retencion_municipal = fields.Boolean('Retención Municipal', help='La compañía practica retenciones municipales a sus proveedores.', default=False)
    aplicar_sobre = fields.Selection([
        ('amount_untaxed', 'Monto sin impuesto'),
        ('amount_total', 'Monto total'),
    ], string='Aplicar sobre', default='amount_untaxed', required=True)

    journal_muni_purchase_id = fields.Many2one(
        'account.journal', string='Diario de Compras Municipal', help="Diario para la retención municipal de compras",
        check_company=True, domain=WH_JOURNAL_DOMAIN)
    journal_muni_sale_id = fields.Many2one(
        'account.journal', string='Diario de Ventas Municipal', help="Diario para la retención municipal de ventas",
        check_company=True, domain=WH_JOURNAL_DOMAIN)
    account_muni_purchase_id = fields.Many2one(
        'account.account', string='Cuenta Retención Municipal Compra', check_company=True,
        domain=[('account_type', '=', PURCHASE_WH_ACCOUNT_TYPE)], help=WH_ACCOUNT_HELP)
    account_muni_sale_id = fields.Many2one(
        'account.account', string='Cuenta Retención Municipal Venta', check_company=True,
        domain=[('account_type', '=', SALE_WH_ACCOUNT_TYPE)], help=WH_ACCOUNT_HELP)


    representante_legal = fields.Char(string='Representante Legal')
    representante_cedula = fields.Char(string='Cédula Representante Legal')
    firma_representante = fields.Binary(string='Firma Representante Legal')

    # Recordatorio al contacto de cada comprobante en borrador: primera quincena (día 15), segunda (último día)
    retention_reminder = fields.Selection(
        [('first', 'Primera Quincena'), ('second', 'Segunda Quincena'), ('both', 'Ambas')],
        string='Recordatorio',
        help='Envía por correo al contacto de cada comprobante de retención en borrador: el día 15 para la '
             'primera quincena y el último día del mes para la segunda. Vacío: no envía recordatorios.')

    @api.depends('chart_template', 'parent_id.chart_template')
    def _compute_l10n_ve_dmp_enabled(self):
        for company in self:
            company.l10n_ve_dmp_enabled = company._l10n_ve_dmp_is_enabled()

    def _l10n_ve_dmp_is_enabled(self):
        """Whether the Venezuelan localization applies to this company: its Fiscal Localization package, or the one
        of its root company for a branch, is Venezuela. False for no company."""
        company = self[:1].sudo()
        return VE_CHART_TEMPLATE in (company.chart_template, company.root_id.chart_template)

    @api.model
    def _l10n_ve_dmp_get_companies(self):
        """Every company the Venezuelan localization applies to, archived ones included."""
        return self.sudo().with_context(active_test=False).search([]).filtered(
            lambda company: company._l10n_ve_dmp_is_enabled()).with_env(self.env)

    @api.depends('currency_id', 'parent_id.retention_currency_id')
    def _compute_retention_currency_id(self):
        for company in self:
            company.retention_currency_id = company.parent_id.retention_currency_id or company.currency_id

    @api.depends('parent_id.l10n_ve_wh_iva_agent', 'parent_id.l10n_ve_islr_agent',
                 'partner_id.wh_iva_agent', 'partner_id.islr_withholding_agent')
    def _compute_l10n_ve_agents(self):
        for company in self:
            if company.parent_id:
                company.l10n_ve_wh_iva_agent = company.parent_id.l10n_ve_wh_iva_agent
                company.l10n_ve_islr_agent = company.parent_id.l10n_ve_islr_agent
            elif company.partner_id:
                # The withholding data of contacts is per company: the company's own, in its own
                partner = company.partner_id.with_company(company._origin or company)
                company.l10n_ve_wh_iva_agent = partner.wh_iva_agent
                company.l10n_ve_islr_agent = partner.islr_withholding_agent
            else:
                # A new company: the defaults of its contact
                company.l10n_ve_wh_iva_agent = False
                company.l10n_ve_islr_agent = True

    # Branches show the status of their root company and do not write it
    def _inverse_l10n_ve_wh_iva_agent(self):
        for company in self.filtered(lambda company: not company.parent_id):
            # sudo: a company being created is not among the companies of the user yet
            partner = company.partner_id.sudo().with_company(company)
            values = {'wh_iva_agent': company.l10n_ve_wh_iva_agent}
            # An agent contact needs a rate (res.partner._check_wh_iva_rate); the company's is the general one
            if company.l10n_ve_wh_iva_agent and not partner.wh_iva_rate:
                values['wh_iva_rate'] = '75'
            partner.write(values)

    def _inverse_l10n_ve_islr_agent(self):
        for company in self.filtered(lambda company: not company.parent_id):
            company.partner_id.sudo().with_company(company).islr_withholding_agent = company.l10n_ve_islr_agent

    @api.onchange('parent_id')
    def _onchange_parent_id_l10n_ve(self):
        # A branch made in the form starts with the settings of its parent; create() does it for code
        if self.parent_id and not self._origin:
            for field_name in L10N_VE_BRANCH_DEFAULT_FIELDS:
                self[field_name] = self.parent_id[field_name]

    def _l10n_ve_get_legal_representative_company(self):
        """Company whose legal representative signs the receipts: this one, or the closest parent company with one,
        as branches share the legal entity of their root company."""
        self.ensure_one()
        return next((company for company in reversed(self.sudo().parent_ids) if company.representante_legal), self.sudo())

    @api.constrains(*L10N_VE_COMPANY_RECORD_FIELDS)
    def _check_l10n_ve_withholding_company(self):
        # res.company does not check the company of its fields (_check_company_auto)
        for company in self:
            for field_name in L10N_VE_COMPANY_RECORD_FIELDS:
                record = company[field_name].sudo()
                if record and not record.filtered_domain(record._check_company_domain(company)):
                    raise ValidationError(_(
                        '%(record)s (%(field)s) belongs to another company than %(company)s.',
                        record=record.display_name, field=company._fields[field_name]._description_string(self.env),
                        company=company.display_name,
                    ))

    def _l10n_ve_check_branches_selected(self):
        """Books and SENIAT files of a company include its branches: the ones not selected in the company
        switcher would be left out without notice, as the documents of the companies not selected are hidden."""
        self.ensure_one()
        if self.env.su:
            return
        missing = self.sudo().search([('id', 'child_of', self.id)]) - self.env.companies
        not_allowed = missing - self.env.user.company_ids
        if not_allowed:
            raise UserError(_(
                'The books and SENIAT files of %(company)s include its branches, and you have no access to %(branches)s.',
                company=self.display_name, branches=', '.join(not_allowed.mapped('display_name')),
            ))
        if missing:
            raise UserError(_(
                'The books and SENIAT files of %(company)s include its branches. Select them in the company '
                'switcher: %(branches)s.',
                company=self.display_name, branches=', '.join(missing.mapped('display_name')),
            ))

    @api.model_create_multi
    def create(self, vals):
        for values in vals:
            if values.get('parent_id'):
                parent = self.browse(values['parent_id']).sudo()
                for field_name in L10N_VE_BRANCH_DEFAULT_FIELDS:
                    values.setdefault(field_name, self._fields[field_name].convert_to_write(parent[field_name], parent))
        res = super(ResCompany, self).create(vals)
        for branch in res.filtered('parent_id'):
            self.env['res.partner'].sudo()._l10n_ve_copy_company_values(branch.parent_id, branch)
        res._l10n_ve_check_email()
        return res

    def write(self, vals):
        res = super(ResCompany, self).write(vals)
        if vals.get('email'):
            self._l10n_ve_check_email()
        return res

    def _l10n_ve_check_email(self):
        # Venezuelan companies only: the other ones keep the native rules
        for company in self.filtered(lambda company: company.email and company._l10n_ve_dmp_is_enabled()):
            if not self._validate_email_addrs(company.email, 'email'):
                raise UserError(_('El email es incorrecto. Ej: cuenta@dominio.xxx. Por favor intente de nuevo'))

    @staticmethod
    def _validate_email_addrs(email, field):
        res = {}
        mail_obj = re.compile(r"""
                    \b             # comienzo de delimitador de palabra
                    [\w.%+-]       # usuario: Cualquier caracter alfanumerico mas los signos (.%+-)
                    +@             # seguido de @
                    [\w.-]         # dominio: Cualquier caracter alfanumerico mas los signos (.-)
                    +\.            # seguido de .
                    [a-zA-Z]{2,6}  # dominio de alto nivel: 2 a 6 letras en minúsculas o mayúsculas.
                    \b             # fin de delimitador de palabra
                    """, re.X)  # bandera de compilacion X: habilita la modo verborrágico, el cual permite organizar
        # el patrón de búsqueda de una forma que sea más sencilla de entender y leer.
        if mail_obj.search(email):
            res = {
                field: email
            }
        return res