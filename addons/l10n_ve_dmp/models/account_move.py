import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command, Domain


_logger = logging.getLogger(__name__)

# retention type -> partner field telling whether the agent withholds it
AGENT_FIELD = {'iva': 'wh_iva_agent', 'islr': 'islr_withholding_agent', 'municipal': 'agente_retencion_mun'}
RETENTION_TYPES = tuple(AGENT_FIELD)


def normalize_control_number(number):
    """Control number as it is compared: letters and digits only, upper case, without leading zeros, so
    "00-00000123", "0000000123" and "123" are the same number. Without digits it is a placeholder ("S/N",
    "N/A") and no number. The migration 19.0.1.5.15 fills the stored key in SQL with the same rule."""
    if not re.search(r'[0-9]', number or ''):
        return False
    return re.sub(r'[^0-9A-Za-z]', '', number).upper().lstrip('0') or False


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 've.filter.partner.mixin']

    iva_retention_id = fields.Many2one('account.retention', string='IVA Withholding', copy=False, readonly=True)
    islr_retention_id = fields.Many2one('account.retention', string='ISLR Withholding', copy=False, readonly=True)
    municipal_retention_id = fields.Many2one('account.retention', string='Municipal Withholding', copy=False, readonly=True)
    iva_voucher_number = fields.Char(string='IVA Receipt Number', compute='_compute_retention_info', copy=False, readonly=True)
    islr_voucher_number = fields.Char(string='ISLR Receipt Number', compute='_compute_retention_info', copy=False, readonly=True)
    municipal_voucher_number = fields.Char(string='Municipal Receipt Number', compute='_compute_retention_info', copy=False, readonly=True)
    iva_retention_amount = fields.Monetary(string='IVA Withheld', compute='_compute_retention_info', currency_field='currency_id', readonly=True)
    islr_retention_amount = fields.Monetary(string='ISLR Withheld', compute='_compute_retention_info', currency_field='currency_id', readonly=True)
    municipal_retention_amount = fields.Monetary(string='Municipal Withheld', compute='_compute_retention_info', currency_field='currency_id', readonly=True)
    # What the receipts not generated yet would withhold, and the invoice total net of all withholdings
    iva_retention_estimate = fields.Monetary(
        string='Estimated IVA Withholding', compute='_compute_retention_estimate', currency_field='currency_id',
        help='IVA the receipt would withhold if it were generated now.',
    )
    islr_retention_estimate = fields.Monetary(
        string='Estimated ISLR Withholding', compute='_compute_retention_estimate', currency_field='currency_id',
        help='ISLR the receipt would withhold if it were generated now. Tarifa N° 2 concepts are left out.',
    )
    municipal_retention_estimate = fields.Monetary(
        string='Estimated Municipal Withholding', compute='_compute_retention_estimate', currency_field='currency_id',
        help='Municipal tax the receipt would withhold if it were generated now.',
    )
    retention_estimate_warning = fields.Text(
        string='Withholdings Not Estimated', compute='_compute_retention_estimate',
        help='What the estimate leaves out, and why.',
    )
    retention_total = fields.Monetary(
        string='Withholdings', compute='_compute_retention_estimate', currency_field='currency_id',
        help='Withheld by the receipts of the invoice, and estimated for the ones not generated yet.',
    )
    retention_estimated = fields.Boolean(compute='_compute_retention_estimate')
    amount_net_after_retention = fields.Monetary(
        string='Net of Withholdings', compute='_compute_retention_estimate', currency_field='currency_id',
        help='Total of the invoice minus the withholdings.',
    )
    # Withholding entries: the receipt they were posted for
    retention_entry_ids = fields.One2many('account.retention', 'move_id', string='Withholding Receipt', readonly=True)
    company_municipal_withholding = fields.Boolean(related='company_id.aplicar_retencion_municipal')
    partner_municipal_agent = fields.Boolean(compute='_compute_partner_municipal_agent')
    # Set when generating found nothing to withhold (no IVA, ISLR base under the minimum...): not pending anymore
    iva_withholding_none = fields.Boolean(copy=False, readonly=True)
    islr_withholding_none = fields.Boolean(copy=False, readonly=True)
    iva_retention_pending = fields.Boolean(
        string='IVA Withholding Pending', compute='_compute_retention_pending', search='_search_iva_retention_pending',
        help='Posted invoice whose IVA withholding receipt is not generated or not emitted yet.',
    )
    islr_retention_pending = fields.Boolean(
        string='ISLR Withholding Pending', compute='_compute_retention_pending', search='_search_islr_retention_pending',
        help='Posted vendor bill with ISLR concepts whose ISLR withholding receipt is not generated or not emitted yet.',
    )

    # Fiscal document data used by the receipts and the purchase / sales books
    control_number = fields.Char(
        string='Control Number', copy=False, index='trigram',
        help='Control number of the fiscal document (pre-printed form, fiscal printer or digital invoice).',
    )
    control_number_key = fields.Char(
        compute='_compute_control_number_key', store=True, index=True, copy=False,
        help='Control number normalized to find the documents that already use it.',
    )
    # Import data of a vendor bill: entered, and reported in the import columns of the purchase book,
    # when the bill is marked as an import invoice
    is_import_invoice = fields.Boolean(
        string='Import Invoice', copy=False,
        help='Vendor bill of an import (customs form, customs agent, foreign vendor): it asks for the import '
             'form and file numbers and the purchase book reports it in the import columns.',
    )
    import_form_number = fields.Char(string='Import Form Number', copy=False)
    import_file_number = fields.Char(string='Import File Number', copy=False)
    import_form_date = fields.Date(string='Import Form Date', copy=False)
    z_report_number = fields.Char(
        string='Z Report Number', copy=False,
        help='Daily Z report of the fiscal printer that issued the invoice. Fiscal printer modules can fill it.',
    )
    export_form_number = fields.Char(string='Export Form Number', copy=False)
    exclude_from_book = fields.Boolean(
        string='Exclude from the Book?', copy=False,
        help='The purchase / sales book leaves out this document and its withholding receipts.',
    )

    def _l10n_ve_dmp_moves(self):
        """The documents of the companies with the Venezuelan package: the only ones the localization acts on."""
        return self.filtered(lambda move: move.company_id._l10n_ve_dmp_is_enabled())

    @api.onchange('is_import_invoice')
    def _onchange_is_import_invoice(self):
        # Data of an import does not stay hidden on a bill that is not one
        if not self.is_import_invoice:
            self.import_form_number = self.import_file_number = self.import_form_date = False

    def _get_partner_filter_type(self):
        if self.is_sale_document(include_receipts=True):
            return 'customer'
        if self.is_purchase_document(include_receipts=True):
            return 'supplier'
        return False

    @api.depends('move_type')
    def _compute_partner_id_domain(self):
        super()._compute_partner_id_domain()

    def _get_fiscal_document_number(self):
        """Number of the document as the partner knows it: our number on sales, the vendor's on purchases."""
        self.ensure_one()
        if self.is_purchase_document(include_receipts=True):
            return self.ref or self.name
        return self.name

    def _get_fiscal_transaction_type(self):
        """Transaction type of the purchase / sales books."""
        self.ensure_one()
        if self.state == 'cancel':
            return '03-ANU'
        if self.move_type in ('out_refund', 'in_refund') or self._get_debit_origin():
            return '02-COMP'
        return '01-REG'

    def _get_debit_origin(self):
        self.ensure_one()
        return self.debit_origin_id

    def _get_affected_invoice(self):
        self.ensure_one()
        return self.reversed_entry_id or self._get_debit_origin()

    @api.depends(
        'iva_retention_id.name', 'iva_retention_id.code', 'iva_retention_id.retention_line_ids.retention_amount',
        'islr_retention_id.name', 'islr_retention_id.code', 'islr_retention_id.retention_line_ids.retention_amount',
        'municipal_retention_id.name', 'municipal_retention_id.code', 'municipal_retention_id.retention_line_ids.retention_amount',
    )
    def _compute_retention_info(self):
        for move in self:
            for retention_type in ('iva', 'islr', 'municipal'):
                retention = move[f'{retention_type}_retention_id']
                lines = retention.retention_line_ids.filtered(lambda line: line.invoice_id == move)
                # An empty recordset is falsy but not a Char: without a receipt the field stays empty
                move[f'{retention_type}_voucher_number'] = retention._get_receipt_number() if retention else False
                move[f'{retention_type}_retention_amount'] = sum(
                    line._get_withheld_invoice_currency() for line in lines
                )

    @api.depends(
        'move_type', 'state', 'company_id', 'partner_id', 'currency_id', 'invoice_date', 'date', 'amount_total',
        'invoice_line_ids.price_subtotal', 'invoice_line_ids.price_total', 'invoice_line_ids.balance',
        'invoice_line_ids.tax_ids', 'invoice_line_ids.islr_concept_id',
        'iva_retention_id.state', 'islr_retention_id.state', 'municipal_retention_id.state',
        'iva_retention_amount', 'islr_retention_amount', 'municipal_retention_amount',
        'iva_withholding_none', 'islr_withholding_none',
    )
    def _compute_retention_estimate(self):
        for move in self:
            total = 0.0
            estimated = False
            warnings = []
            for retention_type in RETENTION_TYPES:
                estimate = 0.0
                retention = move[f'{retention_type}_retention_id'].filtered(lambda retention: retention.state != 'cancel')
                if retention:
                    total += move[f'{retention_type}_retention_amount']
                    estimated = estimated or retention.state == 'draft'
                elif move._needs_retention_estimate(retention_type):
                    # The withholding settings, whoever reads the invoice
                    estimate, warning = move.sudo()._get_retention_estimate(retention_type)
                    total += estimate
                    estimated = estimated or bool(estimate) or bool(warning)
                    if warning:
                        warnings.append(warning)
                move[f'{retention_type}_retention_estimate'] = estimate
            move.retention_estimate_warning = '\n'.join(warnings) or False
            move.retention_total = total
            move.retention_estimated = estimated
            move.amount_net_after_retention = move.amount_total - total

    def _needs_retention_estimate(self, retention_type):
        """Invoice whose receipt of that type is still to be generated: not cancelled, not found to have nothing
        to withhold, and its agent withholds that type. Not the ISLR of sales: customers are ISLR agents by
        default, so it would show on every invoice with an ISLR concept (_get_retention_pending_domain leaves
        them out too); the invoice shows it once the receipt of the customer is generated."""
        self.ensure_one()
        if self.state == 'cancel' or not self.is_invoice(include_receipts=False):
            return False
        if not self.company_id._l10n_ve_dmp_is_enabled():
            return False
        if retention_type == 'islr' and not self.is_purchase_document():
            return False
        if retention_type in ('iva', 'islr') and self[f'{retention_type}_withholding_none']:
            return False
        return self._is_withholding_agent(retention_type)

    def _get_retention_estimate(self, retention_type):
        """(withheld, warning) of the receipt of that type if it were generated now, in the invoice currency: the
        lines it would have, computed in company currency and brought back at the rate of the invoice, as
        account.retention.line._get_withheld_invoice_currency does once the receipt exists. The warning says
        what is left out: Tarifa N° 2 lines, whose rate is known when the receipt is generated, or everything
        when the lines cannot be made (an ISLR concept without a rate, no Tax Unit in force...)."""
        self.ensure_one()
        try:
            commands = self.with_context(retention_estimate=True)._get_retention_line_commands(retention_type, self.currency_id)
        except UserError as error:
            return 0.0, _('%(type)s not estimated: %(error)s', type=retention_type.upper(), error=error.args[0])
        Line = self.env['account.retention.line']
        withheld = 0.0
        warning = False
        for _command, _id, values in commands:
            if self.env['account.wh.islr.rates'].browse(values.get('islr_rate_id')).tariff == 'tarifa_2':
                warning = _(
                    'ISLR: Tarifa N° 2 concepts are left out of the estimate. Their rate depends on what was paid '
                    'in the fiscal year and is computed when the receipt is generated.'
                )
                continue
            withheld += self.company_currency_id.round(Line._get_withheld_amount_for(
                retention_type, values['retention_rate'], values.get('base_percent', 100.0),
                values.get('base_amount_company', 0.0), values.get('iva_amount_company', 0.0),
                values.get('subtract_amount_company', 0.0),
            ))
        return self.currency_id.round(withheld / (self._get_company_currency_rate() or 1.0)), warning

    def _get_company_currency_rate(self):
        """Company currency units per unit of the invoice currency, at the rate the invoice
        was booked with (BCV rate of the invoice)."""
        self.ensure_one()
        if self.currency_id == self.company_currency_id:
            return 1.0
        if self.amount_total:
            return abs(self.amount_total_signed) / abs(self.amount_total)
        return 1 / self.invoice_currency_rate if self.invoice_currency_rate else 1.0

    def _convert_to_retention_currency(self, amount_currency, amount_company, currency):
        """Amount in the currency of a withholding receipt of an invoice figure known in the
        invoice currency and in company currency (as the invoice booked it)."""
        self.ensure_one()
        if currency == self.currency_id:
            return currency.round(amount_currency)
        if currency == self.company_currency_id:
            return currency.round(amount_company)
        return self.company_currency_id._convert(amount_company, currency, self.company_id, self.invoice_date or self.date)

    def _get_iva_taxes(self, taxes):
        """IVA taxes among the taxes of a line (account.tax._l10n_ve_get_iva_taxes). Taxes of a group
        without classification, taken when the line has no classified one, also need a rate here; taxes
        of a group classified as another tax (Not VAT, IGTF) never are."""
        return taxes._l10n_ve_get_iva_taxes().filtered(
            lambda tax: tax.tax_group_id.l10n_ve_tax_type
            or (tax.amount_type in ('percent', 'division', 'fixed') and not self.currency_id.is_zero(tax.amount))
        )

    def _get_iva_retention_line_commands(self, currency):
        """One withholding line per IVA tax of the invoice (8%, 16%, 31%...). The amounts add up
        the tax details of its base lines, discount, down payment and early payment discount lines
        included, so in company currency they are the IVA the invoice charged. The non-deductible
        share of a vendor bill is left in: the withholding is on the IVA charged."""
        self.ensure_one()
        # 75% is the general rate; 100% applies only in the cases set by the Providencia
        retention_rate = float(self.partner_id.commercial_partner_id.with_company(self.company_id).wh_iva_rate or 75.0)
        amount_keys = ('base_amount_currency', 'base_amount', 'tax_amount_currency', 'tax_amount')
        totals = {}
        base_lines, _tax_lines = self._get_rounded_base_and_tax_lines()
        for base_line in base_lines:
            if base_line['special_type'] == 'non_deductible':
                continue
            iva_taxes = self._get_iva_taxes(base_line['tax_ids'])
            for tax_data in base_line['tax_details']['taxes_data']:
                if tax_data['tax'] in iva_taxes:
                    tax_totals = totals.setdefault(tax_data['tax'], dict.fromkeys(amount_keys, 0.0))
                    for key in amount_keys:
                        tax_totals[key] += tax_data[key]
        line_commands = []
        for tax, amounts in totals.items():
            # Tax details follow the sign of the lines, positive on invoices and refunds alike
            if self.currency_id.compare_amounts(amounts['tax_amount_currency'], 0.0) <= 0:
                if not self.currency_id.is_zero(amounts['tax_amount_currency']):
                    # Said when the receipt is generated, not each time the invoice form estimates it
                    log = _logger.debug if self.env.context.get('retention_estimate') else _logger.warning
                    log(
                        'Invoice %s: IVA %s nets to %s and is left out of the withholding.',
                        self.display_name, tax.name, amounts['tax_amount_currency'],
                    )
                continue
            base_company = self.company_currency_id.round(amounts['base_amount'])
            iva_company = self.company_currency_id.round(amounts['tax_amount'])
            line_commands.append((0, 0, {
                'invoice_id': self.id,
                'tax_id': tax.id,
                'base_amount': self._convert_to_retention_currency(
                    amounts['base_amount_currency'], base_company, currency),
                'base_amount_company': base_company,
                'iva_amount': self._convert_to_retention_currency(
                    amounts['tax_amount_currency'], iva_company, currency),
                'iva_amount_company': iva_company,
                'retention_rate': retention_rate,
                'note': tax.invoice_label or tax.name,
            }))
        _logger.debug('[RETENCION IVA] Factura %s: %s lineas de retencion.', self.display_name, len(line_commands))
        return line_commands

    def _get_islr_retention_line_commands(self, currency):
        """One line per ISLR concept of the invoice lines, using the rate of the person type of the
        withheld party (the vendor on purchases, the company on sales), in the receipt currency.
        Minimum and subtrahend are expressed in Tax Units (UT). Nothing on credit notes: ISLR is withheld
        on what is paid or credited, and the SENIAT XML has no negative operations."""
        self.ensure_one()
        if self.move_type in ('in_refund', 'out_refund'):
            return []
        partner = self._get_withheld_partner()
        date = self.invoice_date or self.date
        tax_unit = self.env['account.wh.ut']._get_value(date)
        company = self.company_id
        line_commands = []
        lines_by_concept = self.invoice_line_ids.filtered(
            lambda line: line.display_type == 'product' and line.islr_concept_id.withholdable
        ).grouped('islr_concept_id')
        for concept, lines in lines_by_concept.items():
            rate = concept._get_rate(partner.islr_person_type, date)
            if not rate:
                raise UserError(_(
                    "El concepto de ISLR '%(concept)s' no tiene tarifa para %(person_type)s.",
                    concept=concept.name,
                    person_type=dict(partner._fields['islr_person_type']._description_selection(self.env)).get(
                        partner.islr_person_type, partner.islr_person_type),
                ))
            base_currency = abs(sum(lines.mapped('price_subtotal')))
            base_company = abs(sum(lines.mapped('balance')))
            if rate.base_rule == 'total_without_iva':
                # Art. 9, numeral 14: amount paid / (1 + general IVA rate / 100)
                base_currency = abs(sum(lines.mapped('price_total'))) / (1 + self._get_general_iva_rate() / 100)
                base_company = company.currency_id.round(base_currency * self._get_company_currency_rate())
            if rate.tariff == 'tarifa_2':
                if self.move_type in ('in_refund', 'out_refund'):
                    # A credit note lowers the amount accumulated in the year, nothing is withheld on it
                    # (account.retention.line._get_tarifa_2_history)
                    continue
                # Rate and subtrahend come from the amounts accumulated in the fiscal year:
                # account.retention.line._compute_tarifa_2, once the receipt exists
                line_commands.append((0, 0, {
                    'invoice_id': self.id,
                    'islr_rate_id': rate.id,
                    'base_amount': self._convert_to_retention_currency(base_currency, base_company, currency),
                    'base_amount_company': base_company,
                    'base_percent': rate.base,
                    'retention_rate': 0.0,
                    'note': f'[{rate.code}] {concept.name} (Tarifa N° 2)',
                }))
                continue
            if company.currency_id.compare_amounts(base_company, rate.minimum * tax_unit) <= 0:
                continue
            # The subtrahend is set in bolívares (Tax Units)
            subtract_company = company.currency_id.round(rate.subtract * tax_unit)
            line_commands.append((0, 0, {
                'invoice_id': self.id,
                'islr_rate_id': rate.id,
                'base_amount': self._convert_to_retention_currency(base_currency, base_company, currency),
                'base_amount_company': base_company,
                'base_percent': rate.base,
                'retention_rate': rate.wh_perc,
                'subtract_amount': self._convert_to_retention_currency(
                    subtract_company / self._get_company_currency_rate(), subtract_company, currency),
                'subtract_amount_company': subtract_company,
                'note': f'[{rate.code}] {concept.name}',
            }))
        return line_commands

    def _get_general_iva_rate(self):
        """General IVA rate of the company (16 % by default): the one of its taxes classified as general
        rate (account.tax._l10n_ve_get_general_rate)."""
        self.ensure_one()
        return self.env['account.tax']._l10n_ve_get_general_rate(self.company_id)

    def _get_municipal_retention_line_commands(self, currency):
        """The rate comes from the municipal activity concept of the withheld party (the vendor on
        purchases, the company on sales); without one, from its municipal withholding percentage.
        On sales the customer's configuration is the fallback. No rate, nothing to withhold."""
        self.ensure_one()
        base_currency, base_company = self._l10n_ve_get_municipal_base()
        # The rate of the contact is the one it has in the company of the invoice
        partners = (self._get_withheld_partner() | self.partner_id.commercial_partner_id).with_company(self.company_id)
        for partner in partners:
            concept = partner.municipal_rate_id.filtered(lambda c: c.company_id == self.company_id)[:1]
            rate = concept.rate if concept else partner.porc_reten_muni
            if rate:
                return [(0, 0, {
                    'invoice_id': self.id,
                    'base_amount': self._convert_to_retention_currency(base_currency, base_company, currency),
                    'base_amount_company': base_company,
                    'retention_rate': rate,
                    'municipal_concept_id': concept.id,
                    'note': concept.display_name if concept else False,
                })]
        return []

    def _l10n_ve_get_municipal_base(self):
        """Base of the municipal withholding, positive: (in the invoice currency, in company currency). The
        untaxed amount or the total, as the company withholds (Venezuelan Localization tab of the company)."""
        self.ensure_one()
        total_field = 'amount_total' if self.company_id.aplicar_sobre == 'amount_total' else 'amount_untaxed'
        return abs(self[total_field]), abs(self[f'{total_field}_signed'])

    def _create_retention(self, retention_type):
        return self._create_retentions(retention_type, consolidated=False)

    def _get_withholding_agent(self):
        """Purchases: the company withholds, as the legal entity of its root company, whose RIF its branches share.
        Sales: the customer withholds."""
        self.ensure_one()
        if self.is_purchase_document():
            return self.company_id.sudo().root_id.partner_id.with_env(self.env)
        return self.partner_id.commercial_partner_id

    def _get_withholding_agent_company(self):
        """Company whose withholding data of the agent counts: the root company for the company itself, the company
        of the invoice for the customer."""
        self.ensure_one()
        return self.company_id.sudo().root_id if self.is_purchase_document() else self.company_id

    def _get_withheld_partner(self):
        """The party withheld from: the vendor on purchases, the company on sales."""
        self.ensure_one()
        return self.partner_id.commercial_partner_id if self.is_purchase_document() else self.company_id.partner_id

    def _is_withholding_agent(self, retention_type):
        """Whether that type is withheld on this invoice: the company withholds on purchases (the municipal tax
        when the settings enable it), the customer on sales."""
        self.ensure_one()
        if retention_type == 'municipal' and self.is_purchase_document():
            return self.company_id.aplicar_retencion_municipal
        agent = self._get_withholding_agent().sudo().with_company(self._get_withholding_agent_company())
        return bool(agent[AGENT_FIELD[retention_type]])

    def _check_withholding_agent(self, retention_type):
        self.ensure_one()
        if self._is_withholding_agent(retention_type):
            return
        if retention_type == 'municipal' and self.is_purchase_document():
            raise UserError(_(
                'Enable the municipal withholding of %s in the Venezuelan Localization tab of the company.',
                self.company_id.display_name,
            ))
        if self.is_purchase_document():
            raise UserError(_(
                '%(company)s is not a %(type)s withholding agent: mark it in the Venezuelan Localization tab of the company.',
                company=self.company_id.display_name, type=retention_type.upper(),
            ))
        raise UserError(_(
            "'%(agent)s' is not configured as a %(type)s withholding agent (Withholdings tab of the contact).",
            agent=self._get_withholding_agent().display_name, type=retention_type.upper(),
        ))

    def _get_retention_line_commands(self, retention_type, currency):
        self.ensure_one()
        if retention_type == 'iva':
            return self._get_iva_retention_line_commands(currency)
        if retention_type == 'islr':
            return self._get_islr_retention_line_commands(currency)
        return self._get_municipal_retention_line_commands(currency)

    def _create_retentions(self, retention_type, consolidated=False, raise_if_empty=True):
        """Receipts of the given type for posted invoices, one per invoice or one for all of them.
        Invoices that already have a receipt of that type are left out, and invoices with nothing to
        withhold are marked so they are not pending anymore. Nothing generated at all: raised, or an
        empty recordset with raise_if_empty=False (the marks are kept)."""
        invoices = self.filtered(lambda move: move.is_invoice(include_receipts=False))
        if not invoices:
            raise UserError(_('Select at least one customer or vendor invoice.'))
        not_venezuelan = invoices - invoices._l10n_ve_dmp_moves()
        if not_venezuelan:
            raise UserError(_(
                'Withholding receipts are only for the companies whose Fiscal Localization package is Venezuela: %s.',
                ', '.join(not_venezuelan.company_id.mapped('display_name')),
            ))
        not_posted = invoices.filtered(lambda move: move.state != 'posted')
        if not_posted:
            raise UserError(_(
                'Withholdings are generated from posted invoices: %s.', ', '.join(not_posted.mapped('display_name')),
            ))
        retention_field = f'{retention_type}_retention_id'
        already_generated = invoices.filtered(retention_field)
        if already_generated == invoices:
            raise UserError(_('Some selected invoices already have a %s withholding receipt.', retention_type.upper()))
        invoices -= already_generated
        for invoice in invoices:
            invoice._check_withholding_agent(retention_type)
        if consolidated:
            companies = invoices.company_id
            partners = invoices.mapped('partner_id.commercial_partner_id')
            move_types = set(invoices.mapped('move_type'))
            if len(companies) != 1 or len(partners) != 1 or len(move_types) != 1:
                raise UserError(_('Consolidated withholdings require the same company, partner and document type.'))
            invoice_groups = [invoices]
        else:
            invoice_groups = [invoice for invoice in invoices]

        retentions = self.env['account.retention']
        for invoice_group in invoice_groups:
            first_invoice = invoice_group[0]
            company = first_invoice.company_id
            journal = self.env['account.retention']._get_retention_journal(
                company, retention_type, first_invoice.move_type.startswith('out_'),
            )
            # IVA and ISLR receipts in the currency of the settings; municipal ones in the invoice currency
            if retention_type in ('iva', 'islr'):
                currency = company.retention_currency_id or company.currency_id
            else:
                currency = first_invoice.currency_id
            commands = {invoice: invoice._get_retention_line_commands(retention_type, currency) for invoice in invoice_group}
            nothing_to_withhold = invoice_group.filtered(lambda invoice: not commands[invoice])
            if nothing_to_withhold and retention_type in ('iva', 'islr'):
                nothing_to_withhold.write({f'{retention_type}_withholding_none': True})
            invoice_group -= nothing_to_withhold
            if not invoice_group:
                continue
            retention = self.env['account.retention'].create({
                'company_id': company.id,
                'type_retention': retention_type,
                'type': first_invoice.move_type,
                'partner_id': first_invoice.partner_id.commercial_partner_id.id,
                'currency_id': currency.id,
                'journal_id': journal.id,
                'invoices_ids': [(6, 0, invoice_group.ids)],
                'retention_line_ids': [command for invoice in invoice_group for command in commands[invoice]],
            })
            invoice_group.write({retention_field: retention.id})
            retention.retention_line_ids._compute_tarifa_2()
            retentions |= retention
        if not retentions and raise_if_empty:
            raise UserError(self._get_nothing_to_withhold_message(retention_type))
        return retentions

    @api.model
    def _get_nothing_to_withhold_message(self, retention_type):
        if retention_type == 'islr':
            return _(
                'No hay líneas sujetas a retención de ISLR: asigne un concepto de ISLR a los productos '
                'o líneas de la factura, o verifique que la base supere el monto mínimo de la tarifa.'
            )
        if retention_type == 'iva':
            return _('There are no invoice lines with IVA greater than zero to withhold.')
        return _('There is nothing to withhold on the selected invoices.')

    def _action_generate_retention(self, retention_type):
        """Receipt of the invoice, or a notice when there is nothing to withhold (the invoice is then
        no longer pending)."""
        self.ensure_one()
        retention = self._create_retentions(retention_type, raise_if_empty=False)
        if retention:
            return self._open_retention(retention)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'message': self._get_nothing_to_withhold_message(retention_type),
                'type': 'info',
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @api.model
    def _get_retention_pending_domain(self, retention_type):
        """Posted invoices whose agent withholds that type, whose receipt is missing or still a draft,
        and that were not found to have nothing to withhold. ISLR: vendor bills only (customers are ISLR
        agents by default, so on sales the flag would mark every invoice with an ISLR concept)."""
        retention_field = f'{retention_type}_retention_id'
        agent_field = AGENT_FIELD[retention_type]
        domain = [
            ('company_id', 'in', self.env['res.company']._l10n_ve_dmp_get_companies().ids),
            ('state', '=', 'posted'),
            (f'{retention_type}_withholding_none', '=', False),
            '|', (retention_field, '=', False), (f'{retention_field}.state', '=', 'draft'),
        ]
        agent_companies = self._get_withholding_agent_company_ids(agent_field)
        purchases = [('move_type', 'in', ('in_invoice', 'in_refund')), ('company_id', 'in', agent_companies)]
        if retention_type == 'islr':
            # Credit notes have no ISLR withholding
            return domain + [('move_type', '=', 'in_invoice'), ('company_id', 'in', agent_companies),
                             ('invoice_line_ids.islr_concept_id.withholdable', '=', True)]
        # Customers that withhold, company by company: the withholding data of contacts is per company
        sales = [('move_type', 'in', ('out_invoice', 'out_refund')), *Domain.OR(
            Domain('company_id', '=', company_id) & Domain('commercial_partner_id', 'in', partner_ids)
            for company_id, partner_ids in self._get_withholding_agent_partner_ids(agent_field).items()
        )]
        return domain + ['|', '&', *purchases, '&', *sales, ('amount_tax', '!=', 0)]

    @api.model
    def _get_withholding_agent_company_ids(self, agent_field):
        """Venezuelan companies that withhold that type from their vendors: those whose root company is an agent."""
        companies = self.env['res.company']._l10n_ve_dmp_get_companies().sudo()
        return companies.filtered(
            lambda company: company.root_id.partner_id.with_company(company.root_id)[agent_field]
        ).ids

    @api.model
    def _get_withholding_agent_partner_ids(self, agent_field):
        """{Venezuelan company id: ids of the contacts that withhold that type from it}."""
        Partner = self.env['res.partner'].sudo().with_context(active_test=False)
        return {
            company.id: Partner.with_company(company).search([(agent_field, '=', True)]).ids
            for company in self.env['res.company']._l10n_ve_dmp_get_companies().sudo()
        }

    @api.depends('commercial_partner_id', 'company_id')
    def _compute_partner_municipal_agent(self):
        for move in self:
            move.partner_municipal_agent = move.commercial_partner_id.sudo().with_company(
                move.company_id._origin or move.company_id or self.env.company,
            ).agente_retencion_mun

    def _compute_retention_pending(self):
        for retention_type in ('iva', 'islr'):
            pending = self.filtered_domain(self._get_retention_pending_domain(retention_type))
            for move in self:
                move[f'{retention_type}_retention_pending'] = move in pending

    def _search_iva_retention_pending(self, operator, value):
        if operator != 'in':
            return NotImplemented
        domain = Domain(self._get_retention_pending_domain('iva'))
        return domain if True in value else ~domain

    def _search_islr_retention_pending(self, operator, value):
        if operator != 'in':
            return NotImplemented
        domain = Domain(self._get_retention_pending_domain('islr'))
        return domain if True in value else ~domain

    def _get_retention_receipts(self):
        return self.iva_retention_id | self.islr_retention_id | self.municipal_retention_id

    def _check_draftable(self):
        """An invoice with an emitted withholding receipt, or the entry of an emitted receipt, is only
        reset to draft or cancelled after the receipt is cancelled: it is a declared fiscal document."""
        super()._check_draftable()
        for move in self:
            emitted = move._get_retention_receipts().filtered(lambda retention: retention.state == 'emitted')
            if emitted:
                raise UserError(_(
                    '%(move)s has the withholding receipt(s) %(receipts)s: cancel them before resetting it to '
                    'draft or cancelling it.',
                    move=move.display_name, receipts=', '.join(emitted.mapped('display_name')),
                ))
            emitted = move.sudo().retention_entry_ids.filtered(lambda retention: retention.state == 'emitted')
            if emitted:
                raise UserError(_(
                    'This entry belongs to the withholding receipt %s: cancel the receipt instead.',
                    ', '.join(emitted.mapped('display_name')),
                ))

    def button_draft(self):
        """Draft receipts follow their invoice: they are generated again once it is posted."""
        result = super().button_draft()
        moves = self._l10n_ve_dmp_moves()
        moves._detach_draft_retentions()
        moves.filtered(lambda move: move.iva_withholding_none or move.islr_withholding_none).write(
            {'iva_withholding_none': False, 'islr_withholding_none': False})
        return result

    def _detach_draft_retentions(self):
        # Billing users cannot delete receipts: sudo, only for drafts of these invoices
        for move in self:
            for retention in move._get_retention_receipts().filtered(lambda r: r.state == 'draft').sudo():
                if retention.invoices_ids == move:
                    retention.unlink()
                else:
                    retention.retention_line_ids.filtered(lambda line: line.invoice_id == move).unlink()
                    retention.invoices_ids = [Command.unlink(move.id)]
                    move[f'{retention.type_retention}_retention_id'] = False

    def _reverse_moves(self, default_values_list=None, cancel=False):
        # A full reversal would unreconcile the withholding from the invoice and leave the receipt declared
        if cancel:
            emitted = self._get_retention_receipts().filtered(lambda retention: retention.state == 'emitted')
            if emitted:
                raise UserError(_(
                    'Cancel the withholding receipt(s) %s before cancelling the invoice with a credit note.',
                    ', '.join(emitted.mapped('display_name')),
                ))
        return super()._reverse_moves(default_values_list=default_values_list, cancel=cancel)

    def _check_vendor_note_number(self):
        """Vendor credit and debit notes carry the number the vendor gave them in the reference: the purchase
        book and the withholding receipts print it. Odoo fills the reference with its own text when it creates
        the note ("Reversal of: BILL/...", the original bill number), which is not that number."""
        for move in self._l10n_ve_dmp_moves().filtered(lambda move: move.is_purchase_document()):
            affected = move._get_affected_invoice()
            if move.move_type != 'in_refund' and not affected:
                continue
            note = _('credit note') if move.move_type == 'in_refund' else _('debit note')
            if not (move.ref or '').strip():
                raise UserError(_(
                    'Enter in the reference of the %(note)s %(move)s the number the vendor gave it.',
                    note=note, move=move.display_name,
                ))
            if affected.name and affected.name in move.ref:
                raise UserError(_(
                    'The reference of the %(note)s %(move)s is the text Odoo filled in (%(ref)s). '
                    'Replace it with the number the vendor gave the %(note)s.',
                    note=note, move=move.display_name, ref=move.ref,
                ))

    @api.depends('control_number')
    def _compute_control_number_key(self):
        for move in self:
            move.control_number_key = normalize_control_number(move.control_number)

    def _is_control_number_in_use(self):
        """Document whose control number nobody else can use, as the books report them: sales documents posted
        or cancelled after being numbered (a cancelled form is reported, 03-ANU), vendor documents posted."""
        self.ensure_one()
        if self.move_type in ('out_invoice', 'out_refund'):
            return self.state == 'posted' or (self.state == 'cancel' and self.name not in (False, '/'))
        return self.move_type in ('in_invoice', 'in_refund') and self.state == 'posted'

    def _get_control_number_duplicates_domain(self, key):
        """Documents in use with that control number key: the sales documents of the same taxpayer (branches
        share the RIF of their root company), the documents of the same vendor in the company group."""
        self.ensure_one()
        domain = [
            ('id', '!=', self.id),
            ('control_number_key', '=', key),
            ('company_id', 'child_of', self.company_id.root_id.id),
        ]
        if self.is_sale_document():
            return domain + [
                ('move_type', 'in', ('out_invoice', 'out_refund')),
                '|', ('state', '=', 'posted'), '&', ('state', '=', 'cancel'), ('name', 'not in', [False, '/']),
            ]
        return domain + [
            ('move_type', 'in', ('in_invoice', 'in_refund')),
            ('state', '=', 'posted'),
            ('commercial_partner_id', '=', self.commercial_partner_id.id),
        ]

    def _find_control_number_duplicate(self, key):
        self.ensure_one()
        # No key, no number: it would match every document without one
        if not key:
            return self.browse()
        # Every company of the group, whatever the companies of the user
        return self.sudo().search(self._get_control_number_duplicates_domain(key), limit=1)

    @api.constrains('control_number', 'state', 'partner_id', 'company_id', 'move_type')
    def _check_control_number_unique(self):
        for move in self._l10n_ve_dmp_moves():
            if not move.control_number_key or not move._is_control_number_in_use():
                continue
            duplicate = move._find_control_number_duplicate(move.control_number_key)
            if not duplicate:
                continue
            if move.is_sale_document():
                raise ValidationError(_(
                    'The control number %(number)s of %(move)s is already used by %(other)s.',
                    number=move.control_number, move=move.display_name, other=duplicate.display_name,
                ))
            raise ValidationError(_(
                'The control number %(number)s of %(move)s is already used by %(other)s of %(partner)s.',
                number=move.control_number, move=move.display_name, other=duplicate.display_name,
                partner=move.commercial_partner_id.display_name,
            ))

    def _assign_control_number(self):
        """Customer documents of journals with the automatic control number, posted without one, get the next
        number of the journal sequence, in the order of their dates and numbers. A number already used stops
        the posting: the next number of the journal is to be set after the numbers typed by hand."""
        to_number = self._l10n_ve_dmp_moves().filtered(lambda move: (
            move.move_type in ('out_invoice', 'out_refund')
            and not (move.control_number or '').strip()
            and move.journal_id.control_number_auto
        ))
        for move in to_number.sorted(lambda move: (move.date, move.name or '', move.id)):
            journal = move.journal_id
            # Its sequence was deleted: the one of the company again (billing users do not write journals)
            journal.sudo()._ensure_control_number_sequence()
            sequence = journal.control_number_sequence_id.sudo()
            number = sequence.next_by_id(sequence_date=move.date)
            # The no gap sequence moves on in SQL: the next number of every journal sharing it is read again
            sequence.invalidate_recordset(['number_next_actual'])
            self.env['account.journal'].invalidate_model(['control_number_next'])
            duplicate = move._find_control_number_duplicate(normalize_control_number(number))
            if duplicate:
                raise UserError(_(
                    'The next control number of the journal %(journal)s, %(number)s, is already used by %(move)s. '
                    'Set the next control number of the journal after the last one used.',
                    journal=journal.display_name, number=number, move=duplicate.display_name,
                ))
            move.control_number = number

    @api.ondelete(at_uninstall=False)
    def _unlink_except_numbered_sale(self):
        """A customer document that was posted with a control number used that form: it is cancelled, so the
        sales book reports it (03-ANU), not deleted."""
        for move in self._l10n_ve_dmp_moves():
            if move.move_type in ('out_invoice', 'out_refund') and move.control_number_key and move.name not in (False, '/'):
                raise UserError(_(
                    '%(move)s has the control number %(number)s: cancel it instead of deleting it.',
                    move=move.display_name, number=move.control_number,
                ))

    def _post(self, soft=True):
        self._check_vendor_note_number()
        posted = super()._post(soft=soft)
        # Credit notes cancelling an invoice are fiscal documents too
        posted._assign_control_number()
        if self.env.context.get('move_reverse_cancel'):
            return posted
        # Optional draft receipts when a vendor bill is posted (Venezuelan Localization tab of the company)
        for invoice in posted._l10n_ve_dmp_moves().filtered(lambda move: move.is_purchase_document()):
            for retention_type in ('iva', 'islr'):
                if not invoice.company_id[f'retention_auto_{retention_type}'] or invoice[f'{retention_type}_retention_id']:
                    continue
                try:
                    with self.env.cr.savepoint():
                        invoice._create_retentions(retention_type, raise_if_empty=False).auto_created = True
                except UserError as error:
                    # Nothing to withhold on this bill, or the company is not an agent for it
                    _logger.info('No draft %s withholding for %s: %s', retention_type, invoice.display_name, error)
        return posted

    def _open_retention_wizard(self, retention_type=False):
        context = dict(self.env.context, active_model='account.move', active_ids=self.ids)
        if retention_type:
            context.update({
                'default_generate_iva': retention_type == 'iva',
                'default_generate_islr': retention_type == 'islr',
                'default_generate_municipal': retention_type == 'municipal',
            })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Generate Withholdings'),
            'res_model': 'account.retention.generate.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': context,
        }

    def action_open_retention_wizard(self):
        return self._open_retention_wizard()

    def action_generate_iva_retention(self):
        return self._action_generate_retention('iva')

    def action_generate_islr_retention(self):
        return self._action_generate_retention('islr')

    def action_generate_municipal_retention(self):
        return self._action_generate_retention('municipal')

    def _open_retention(self, retention):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.retention',
            'res_id': retention.id,
            'view_mode': 'form',
        }

    @api.onchange('partner_id')
    def _onchange_partner_id_vat_warning(self):
        return self._l10n_ve_get_missing_vat_warning()
