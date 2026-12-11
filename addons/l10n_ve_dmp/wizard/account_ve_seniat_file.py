import base64
import calendar
from datetime import date
from xml.etree import ElementTree

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


def _months():
    return [(f'{month:02d}', f'{month:02d}') for month in range(1, 13)]


class AccountVeSeniatFile(models.TransientModel):
    """Files the withholding agent uploads to the SENIAT portal:
    - IVA: TXT per fortnight, 16 tab separated columns (SENIAT IVA withholdings instructivo).
    - ISLR: monthly XML relation of withholdings (SENIAT ISLR XML instructivo).
    """
    _name = 'account.ve.seniat.file'
    _description = 'SENIAT Withholding Files'

    company_id = fields.Many2one(
        'res.company', string='Company', required=True, default=lambda self: self.env.company,
    )
    file_type = fields.Selection(
        [('iva_txt', 'IVA withholdings (TXT, fortnightly)'), ('islr_xml', 'ISLR withholdings (XML, monthly)')],
        string='File Type', required=True, default='iva_txt',
    )
    journal_type = fields.Selection(
        [('purchase', 'Compras'), ('sale', 'Ventas')],
        compute='_compute_journal_type',
    )
    journal_ids = fields.Many2many(
        'account.journal',
        'account_ve_seniat_file_journal_rel',
        'wizard_id',
        'journal_id',
        string='Diarios',
        help='Diarios incluidos en el archivo según el tipo seleccionado. Si se deja vacío, busca en todos los diarios.',
    )
    year = fields.Integer(string='Year', required=True, default=lambda self: fields.Date.context_today(self).year)
    month = fields.Selection(
        _months(), string='Month', required=True,
        default=lambda self: f'{fields.Date.context_today(self).month:02d}',
    )
    fortnight = fields.Selection(
        [('1', 'First (days 1 to 15)'), ('2', 'Second (day 16 to end of month)')],
        string='Fortnight', default=lambda self: '1' if fields.Date.context_today(self).day <= 15 else '2',
    )
    file_data = fields.Binary(string='File', readonly=True, attachment=False)
    file_name = fields.Char(string='File Name', readonly=True)

    def _get_journal_type(self):
        """Journal type ('purchase' or 'sale') matching the selected file_type."""
        self.ensure_one()
        return 'purchase'

    @api.depends('file_type')
    def _compute_journal_type(self):
        for wizard in self:
            wizard.journal_type = wizard._get_journal_type()

    @api.onchange('file_type', 'company_id')
    def _onchange_file_type_journals(self):
        expected_type = self._get_journal_type()
        self.journal_ids = self.journal_ids.filtered(
            lambda j: j.type == expected_type and (not self.company_id or self.company_id in j.company_id.parent_ids)
        )

    @api.constrains('journal_ids', 'company_id', 'file_type')
    def _check_journal_ids(self):
        for wizard in self.filtered('journal_ids'):
            expected_type = wizard._get_journal_type()
            expected_label = _('ventas') if expected_type == 'sale' else _('compras')
            for journal in wizard.journal_ids:
                if journal.type != expected_type:
                    raise ValidationError(_(
                        "El diario '%(journal)s' debe ser un diario de %(type)s para este tipo de archivo.",
                        journal=journal.display_name, type=expected_label,
                    ))
                if wizard.company_id not in journal.company_id.parent_ids:
                    raise ValidationError(_(
                        "El diario '%(journal)s' no pertenece a '%(company)s' ni a sus sucursales.",
                        journal=journal.display_name, company=wizard.company_id.display_name,
                    ))

    def _invoice_included(self, invoice):
        self.ensure_one()
        return not invoice.exclude_from_book and (not self.journal_ids or invoice.journal_id in self.journal_ids)

    def _get_period(self):
        return f'{self.year}{self.month}'

    def _get_period_dates(self):
        self.ensure_one()
        year, month = self.year, int(self.month)
        last_day = calendar.monthrange(year, month)[1]
        if self.file_type == 'iva_txt':
            if self.fortnight == '1':
                return date(year, month, 1), date(year, month, 15)
            return date(year, month, 16), date(year, month, last_day)
        return date(year, month, 1), date(year, month, last_day)

    def _get_retentions(self, type_retention, raise_if_empty=True):
        """Emitted receipts the company issued to vendors in the period."""
        date_from, date_to = self._get_period_dates()
        retentions = self.env['account.retention'].search([
            ('company_id', 'child_of', self.company_id.id),
            ('type_retention', '=', type_retention),
            ('retention_scope', '=', 'supplier'),
            ('state', '=', 'emitted'),
            ('date_emision', '>=', date_from),
            ('date_emision', '<=', date_to),
        ], order='name')
        retentions = retentions.filtered(
            lambda retention: not retention.invoices_ids
            or any(self._invoice_included(invoice) for invoice in retention.invoices_ids)
        )
        if not retentions and raise_if_empty:
            raise UserError(_(
                'There are no emitted %(type)s withholding receipts between %(date_from)s and %(date_to)s.',
                type=type_retention.upper(), date_from=date_from, date_to=date_to,
            ))
        return retentions

    @staticmethod
    def _amount(value):
        return f'{abs(value):.2f}'

    @staticmethod
    def _digits(value):
        return ''.join(char for char in (value or '') if char.isdigit())

    @staticmethod
    def _alphanumeric(value, size, last=False):
        """Document and control numbers as the portal takes them: letters and digits only (no dashes nor
        spaces), the first `size` characters, or the last ones with `last`."""
        value = ''.join(char for char in (value or '') if char.isalnum())
        return value[-size:] if last else value[:size]

    def _get_iva_txt(self):
        company_rif = self.company_id.partner_id._get_rif()
        period = self._get_period()
        rows = []
        for retention in self._get_retentions('iva'):
            for line in retention._get_report_lines():
                invoice = line['invoice']
                if not self._invoice_included(invoice):
                    continue
                document_type = '03' if line['is_credit_note'] else '02' if line['is_debit_note'] else '01'
                rows.append('\t'.join([
                    company_rif,                                                   # 1 RIF agente
                    period,                                                        # 2 período AAAAMM
                    line['date'].strftime('%Y-%m-%d'),                             # 3 fecha documento
                    'C',                                                           # 4 tipo de operación
                    document_type,                                                 # 5 tipo de documento
                    invoice.partner_id.commercial_partner_id._get_rif() or '0',    # 6 RIF del proveedor
                    self._alphanumeric(line['document_number'], 20) or '0',        # 7 número de documento
                    self._alphanumeric(line['control_number'], 20) or '0',         # 8 número de control
                    self._amount(invoice.amount_total_signed),                     # 9 monto del documento
                    self._amount(line['base_amount']),                             # 10 base imponible
                    self._amount(line['retention_amount']),                        # 11 IVA retenido
                    self._alphanumeric(line['affected_invoice'], 20) or '0',       # 12 documento afectado
                    retention._get_receipt_number(),                               # 13 número de comprobante
                    self._amount(line['exempt_amount']),                           # 14 monto exento
                    self._amount(line['tax_rate']),                                # 15 alícuota
                    self._digits(invoice.import_file_number) or '0',               # 16 número de expediente
                ]))
        # Line feed only, as the files the portal accepted
        return '\n'.join(rows) + '\n'

    @staticmethod
    def _get_islr_xml_rate(line):
        """Rate of an ISLR line in the XML. The portal computes the total to remit as amount x rate and applies
        the subtrahend itself to the codes of resident individuals: those keep their rate; any other line (taxable
        base under 100 %, Tarifa N° 2) reports the effective rate, withheld / amount."""
        if line['has_subtrahend'] or not line['base_amount']:
            return line['retention_rate']
        return line['retention_amount'] / line['base_amount'] * 100

    def _get_islr_xml_rows(self):
        """(RifRetenido, NumeroFactura, NumeroControl, FechaOperacion, CodigoConcepto, MontoOperacion,
        PorcentajeRetencion) of the vendors withheld in the month, then of the employees."""
        rows = []
        for retention in self._get_retentions('islr', raise_if_empty=False):
            for line in retention._get_report_lines():
                invoice = line['invoice']
                if not self._invoice_included(invoice):
                    continue
                # A credit note is not a payment: the XML has no negative operations
                if line['is_credit_note']:
                    continue
                rows.append((
                    invoice.partner_id.commercial_partner_id._get_rif(),
                    self._alphanumeric(line['document_number'], 10, last=True) or '0',
                    self._alphanumeric(line['control_number'], 10, last=True) or 'NA',
                    # Date of the payment or credit in account; it must belong to the declared period
                    retention.date_emision,
                    line['concept_code'],
                    line['base_amount'],
                    self._get_islr_xml_rate(line),
                ))
        date_from, date_to = self._get_period_dates()
        employees = self.env['account.wh.islr.employee'].search([
            ('company_id', 'child_of', self.company_id.id),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
        ], order='date, name')
        for employee in employees:
            rows.append((
                self._alphanumeric(employee.rif, 10).upper(), '0', 'NA', employee.date,
                employee.concept_code, employee.amount, employee.rate,
            ))
        return rows

    def _get_islr_xml(self):
        rows = self._get_islr_xml_rows()
        if not rows:
            date_from, date_to = self._get_period_dates()
            raise UserError(_(
                'There are no emitted %(type)s withholding receipts between %(date_from)s and %(date_to)s.',
                type='ISLR', date_from=date_from, date_to=date_to,
            ))
        root = ElementTree.Element('RelacionRetencionesISLR', {
            'RifAgente': self.company_id.partner_id._get_rif(),
            'Periodo': self._get_period(),
        })
        tags = ('RifRetenido', 'NumeroFactura', 'NumeroControl', 'FechaOperacion', 'CodigoConcepto',
                'MontoOperacion', 'PorcentajeRetencion')
        for rif, number, control, operation_date, code, amount, rate in rows:
            detail = ElementTree.SubElement(root, 'DetalleRetencion')
            values = (rif, number, control, operation_date.strftime('%d/%m/%Y'), code, f'{amount:.2f}', f'{rate:.2f}')
            for tag, text in zip(tags, values):
                ElementTree.SubElement(detail, tag).text = text
        # On one line after the declaration, as the files the portal accepted
        return ElementTree.tostring(root, encoding='ISO-8859-1', xml_declaration=True)

    def action_generate(self):
        self.ensure_one()
        self.company_id._l10n_ve_check_branches_selected()
        company_rif = self.company_id.partner_id._get_rif()
        if not company_rif:
            raise UserError(_('Set the RIF of the company before generating SENIAT files.'))
        if self.file_type == 'iva_txt':
            content = self._get_iva_txt().encode('latin-1', errors='replace')
            file_name = f'Retenciones_IVA_{company_rif}_{self._get_period()}_Q{self.fortnight}.txt'
        else:
            content = self._get_islr_xml()
            file_name = f'XML_relacionRetencionesISLR_{company_rif}_{self._get_period()}.xml'
        self.write({'file_data': base64.b64encode(content), 'file_name': file_name})
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{self._name}/{self.id}/file_data/{file_name}?download=true',
            'target': 'self',
        }
