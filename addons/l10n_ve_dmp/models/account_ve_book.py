import base64
import io
import re
from collections import defaultdict

import xlsxwriter
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .account_tax_group import DEFAULT_GENERAL_RATE, ZERO_RATE_VAT_TYPES, get_rate_class

TAX_CLASSES = ('exempt', 'general', 'reduced', 'additional')
REFUND_TYPES = ('out_refund', 'in_refund')

# Look of the printed and Excel books, as the ones of DU-CA
BOOK_HEADING_COLOR = '#fff5af'
XLSX_FIRST_COL = 1  # the tables start at column B
# (first, last) columns of the concept, base, tax [and withheld] of the summary:
# L:T, U:Y, Z:AC on purchases; L:R, S:U, V:X, Y:AA on sales
XLSX_PURCHASE_SUMMARY_SPANS = ((11, 19), (20, 24), (25, 28))
XLSX_SALE_SUMMARY_SPANS = ((11, 17), (18, 20), (21, 23), (24, 26))

# Imports and IVA withheld by rate: not printed as columns, the summary splits its rows with them
IMPORT_CLASS_KEYS = (
    'import_general_base', 'import_general_tax', 'import_reduced_base', 'import_reduced_tax',
    'import_additional_base', 'import_additional_tax',
)
WITHHELD_CLASS_KEYS = ('wh_general_amount', 'wh_reduced_amount', 'wh_additional_amount')
# Money values of a book line, in company currency
AMOUNT_KEYS = (
    'total', 'exempt', 'export',
    'general_base', 'general_tax', 'reduced_base', 'reduced_tax',
    'additional_base', 'additional_tax', 'import_exempt', 'import_base', 'import_tax',
    'wh_amount',
) + IMPORT_CLASS_KEYS + WITHHELD_CLASS_KEYS
RATE_KEYS = ('general_rate', 'reduced_rate', 'additional_rate', 'import_rate')
TEXT_KEYS = (
    'rif', 'partner_name', 'person_type', 'invoice_number', 'debit_note_number', 'credit_note_number',
    'control_number', 'transaction_type', 'affected_invoice', 'import_form', 'import_file', 'z_report',
    'export_form', 'wh_number',
)
# Values of a book line that the PDF and the Excel print
PRINT_KEYS = ('sequence', 'date', 'wh_date') + TEXT_KEYS + RATE_KEYS + AMOUNT_KEYS
TAXED_BASE_KEYS = ('general_base', 'reduced_base', 'additional_base', 'import_base')
TAX_KEYS = ('general_tax', 'reduced_tax', 'additional_tax', 'import_tax')

# Changing any of these makes the loaded book data obsolete
BOOK_SCOPE_FIELDS = ('company_id', 'book_type', 'date_from', 'date_to', 'journal_ids')


class AccountVeBook(models.Model):
    _name = 'account.ve.book'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Fiscal Book'
    _order = 'date_from desc, book_type, id desc'
    _check_company_auto = True

    name = fields.Char(string='Name', required=True, tracking=True)
    state = fields.Selection(
        [
            ('draft', 'Analysis'),
            ('to_approve', 'Pending Approval'),
            ('approved', 'Approved'),
            ('cancel', 'Canceled'),
        ],
        string='Status', default='draft', required=True, copy=False, index=True, tracking=True,
    )
    company_id = fields.Many2one(
        'res.company', string='Company', required=True, default=lambda self: self.env.company,
        tracking=True,
    )
    currency_id = fields.Many2one(related='company_id.currency_id')
    book_type = fields.Selection(
        [('purchase', 'Purchase Book'), ('sale', 'Sales Book')],
        string='Book', required=True, default='purchase', tracking=True,
    )
    journal_ids = fields.Many2many(
        'account.journal',
        'account_ve_book_journal_rel',
        'book_id',
        'journal_id',
        string='Diarios',
        tracking=True,
        help='Diarios incluidos en el libro según el tipo (compras o ventas). Si se deja vacío, se incluyen todos.',
    )
    date_from = fields.Date(
        string='From', required=True, tracking=True,
        default=lambda self: fields.Date.context_today(self).replace(day=1),
    )
    date_to = fields.Date(
        string='To', required=True, tracking=True,
        default=lambda self: fields.Date.context_today(self).replace(day=1) + relativedelta(months=1, days=-1),
    )
    last_update = fields.Datetime(string='Last Update', readonly=True, copy=False)
    line_ids = fields.One2many(
        'account.ve.book.line', 'book_id', string='Fiscal Invoices', readonly=True, copy=False,
    )
    retention_ids = fields.One2many(
        'account.ve.book.retention', 'book_id', string='Withholdings', readonly=True, copy=False,
    )
    summary_document_ids = fields.One2many(
        'account.ve.book.summary', 'book_id', string='Documents Summary', readonly=True, copy=False,
        domain=[('section', '=', 'document')],
    )
    summary_retention_ids = fields.One2many(
        'account.ve.book.summary', 'book_id', string='Withholdings Summary', readonly=True, copy=False,
        domain=[('section', '=', 'retention')],
    )
    file_data = fields.Binary(string='File', readonly=True, attachment=False, copy=False)
    file_name = fields.Char(string='File Name', readonly=True, copy=False)
    # Branches are child companies: their documents are in the books of their parent
    has_branches = fields.Boolean(compute='_compute_has_branches')
    branch_detail = fields.Boolean(
        string='Detail by Branch',
        help='After the consolidated book, the PDF and the Excel give one book per branch, with its own '
             'documents, totals and summary.',
    )

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for book in self:
            if book.date_from > book.date_to:
                raise UserError(_('The start date must be before the end date.'))

    @api.onchange('book_type', 'company_id')
    def _onchange_book_scope_journals(self):
        expected_type = 'sale' if self.book_type == 'sale' else 'purchase'
        self.journal_ids = self.journal_ids.filtered(
            lambda j: j.type == expected_type and (not self.company_id or self.company_id in j.company_id.parent_ids)
        )

    @api.constrains('journal_ids', 'company_id', 'book_type')
    def _check_journal_ids(self):
        for book in self.filtered('journal_ids'):
            expected_type = 'sale' if book.book_type == 'sale' else 'purchase'
            for journal in book.journal_ids:
                if journal.type != expected_type:
                    raise ValidationError(_(
                        "El diario '%(journal)s' no corresponde al tipo de libro '%(book)s'.",
                        journal=journal.display_name, book=book.display_name,
                    ))
                if book.company_id not in journal.company_id.parent_ids:
                    raise ValidationError(_(
                        "El diario '%(journal)s' no pertenece a '%(company)s' ni a sus sucursales.",
                        journal=journal.display_name, company=book.company_id.display_name,
                    ))

    @api.depends('company_id')
    def _compute_has_branches(self):
        for book in self:
            book.has_branches = bool(book.company_id.child_ids)

    def write(self, vals):
        res = super().write(vals)
        if any(field_name in vals for field_name in BOOK_SCOPE_FIELDS):
            self._clear_book()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_approval(self):
        if any(book.state in ('to_approve', 'approved') for book in self):
            raise UserError(_('Only books in analysis or cancelled can be deleted.'))

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------

    def _check_state(self, states, message):
        if any(book.state not in states for book in self):
            raise UserError(message)

    def action_update_book(self):
        self._check_state(('draft',), _('Only books in analysis can be updated.'))
        for book in self:
            book.company_id._l10n_ve_check_branches_selected()
            book._clear_book()
            lines = book._get_book_lines()
            retentions = book._get_retention_lines()
            self.env['account.ve.book.line'].create([{**line, 'book_id': book.id} for line in lines])
            self.env['account.ve.book.retention'].create([{**line, 'book_id': book.id} for line in retentions])
            self.env['account.ve.book.summary'].create([
                {**line, 'book_id': book.id} for line in book._get_summary_lines(lines, retentions)
            ])
            book.last_update = fields.Datetime.now()

    def action_to_approve(self):
        self._check_state(('draft',), _('Only books in analysis can be sent for approval.'))
        if not all(self.mapped('last_update')):
            raise UserError(_('Update the book before sending it for approval.'))
        self.state = 'to_approve'

    def action_approve(self):
        self._check_state(('to_approve',), _('Only books pending approval can be approved.'))
        self.state = 'approved'

    def action_draft(self):
        self.state = 'draft'

    def action_cancel(self):
        self.state = 'cancel'

    def _clear_book(self):
        self.line_ids.unlink()
        self.retention_ids.unlink()
        self.env['account.ve.book.summary'].search([('book_id', 'in', self.ids)]).unlink()
        self.filtered('last_update').last_update = False

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    def _get_documents(self):
        self.ensure_one()
        is_sale = self.book_type == 'sale'
        domain = [
            ('company_id', 'child_of', self.company_id.id),
            ('move_type', 'in', ('out_invoice', 'out_refund') if is_sale else ('in_invoice', 'in_refund')),
            ('date', '>=', self.date_from),
            ('date', '<=', self.date_to),
            ('exclude_from_book', '=', False),
        ]
        if self.journal_ids:
            domain.append(('journal_id', 'in', self.journal_ids.ids))
        # Cancelled sales documents keep their number and are reported as 03-ANU
        states = ('posted', 'cancel') if is_sale else ('posted',)
        moves = self.env['account.move'].search(domain + [('state', 'in', states)])
        moves = moves.filtered(lambda move: move.state == 'posted' or move.name not in (False, '/'))
        return moves.sorted(lambda move: (move.invoice_date or move.date, move.name or ''))

    @api.model
    def _get_tax_class(self, tax, general_rate=DEFAULT_GENERAL_RATE):
        """Book class of an IVA tax (TAX_CLASSES): the IVA class of the tax (account.tax._l10n_ve_get_iva_class),
        SDCF taxes being exempt. A tax that is not IVA (older receipt lines) goes by its rate."""
        iva_class = tax._l10n_ve_get_iva_class(general_rate)
        if iva_class in ZERO_RATE_VAT_TYPES:
            return 'exempt'
        return iva_class or get_rate_class(tax.amount, general_rate)

    @api.model
    def _get_iva_taxes(self, taxes):
        """IVA taxes among the taxes of an invoice line: the ones of a tax group classified as IVA. Taxes
        of a group without classification count as IVA when the line has no classified one; taxes of a
        group classified as another tax (Not VAT, IGTF) never do."""
        return taxes._l10n_ve_get_iva_taxes()

    @api.model
    def _get_line_class(self, taxes, general_rate):
        """IVA class of an invoice line. A line taxed at the general plus the additional rate (luxury
        goods taxed with two taxes) belongs to the additional rate, with its base counted once."""
        classes = {self._get_tax_class(tax, general_rate) for tax in taxes}
        return next((tax_class for tax_class in ('additional', 'general', 'reduced') if tax_class in classes), 'exempt')

    def _get_tax_breakdown(self, move):
        """Base, rate and tax per IVA class of a document, in company currency, positive on invoices and
        credit notes alike. Discount and down payment lines (negative) lower the base of their class.
        'sdcf' is the part of the exempt base without right to tax credit. 'tax_classes' tells, for each
        IVA tax, the share of its amount that belongs to each class."""
        breakdown = {key: {'base': 0.0, 'tax': 0.0, 'rate': 0.0} for key in TAX_CLASSES + ('sdcf',)}
        currency = move.company_currency_id
        general_rate = move._get_general_iva_rate()
        # Balances are negative on the income lines of invoices and on the expense lines of vendor credit notes
        sign = -1 if move.is_inbound(include_receipts=True) else 1
        class_bases_by_tax = defaultdict(lambda: defaultdict(float))
        bases_by_rate = defaultdict(lambda: defaultdict(float))
        for line in move.invoice_line_ids.filtered(lambda line: line.display_type == 'product'):
            base = line.balance * sign
            taxes = self._get_iva_taxes(line.tax_ids)
            line_class = self._get_line_class(taxes, general_rate)
            breakdown[line_class]['base'] += base
            if any(tax._l10n_ve_get_iva_class(general_rate) == 'sdcf' for tax in taxes):
                breakdown['sdcf']['base'] += base
            if line_class != 'exempt':
                # 31 % for a 31 % tax, and for a 16 % plus a 15 % one
                rate = sum(tax.amount for tax in taxes if self._get_tax_class(tax, general_rate) != 'exempt')
                bases_by_rate[line_class][rate] += abs(base)
            for tax in taxes:
                class_bases_by_tax[tax][line_class] += base
        # The rate printed for a class: the one of most of its base
        for tax_class, bases in bases_by_rate.items():
            breakdown[tax_class]['rate'] = max(bases, key=bases.get)

        # Only the IVA taxes of the lines; each one goes to the classes of the lines it was computed on
        tax_classes = {}
        tax_lines = move.line_ids.filtered(lambda line: line.tax_line_id in class_bases_by_tax)
        for tax, lines in tax_lines.grouped('tax_line_id').items():
            amount = sum(lines.mapped('balance')) * sign
            class_bases = {key: base for key, base in class_bases_by_tax[tax].items() if base}
            total_base = sum(class_bases.values())
            if len(class_bases) < 2 or currency.is_zero(total_base):
                shares = {next(iter(class_bases), self._get_tax_class(tax, general_rate)): 1.0}
            else:
                shares = {key: base / total_base for key, base in class_bases.items()}
            tax_classes[tax.id] = shares
            allocated = 0.0
            for index, (tax_class, share) in enumerate(shares.items()):
                # The last class takes the rounding difference
                part = amount - allocated if index == len(shares) - 1 else currency.round(amount * share)
                breakdown[tax_class]['tax'] += part
                allocated += part
        breakdown['tax_classes'] = tax_classes
        return breakdown

    def _get_retention_period_domain(self):
        """Receipts that belong to the book period: by their emission date, and on sales by the date they
        were received from the customer (the emission date when it was not recorded)."""
        def in_period(field_name):
            return [(field_name, '>=', self.date_from), (field_name, '<=', self.date_to)]

        if self.book_type == 'purchase':
            return in_period('date_emision')
        return [
            '|',
            '&', ('date_reception', '!=', False), '&', *in_period('date_reception'),
            '&', ('date_reception', '=', False), '&', *in_period('date_emision'),
        ]

    def _get_iva_retention(self, move):
        """Emitted IVA receipt of the document, when it belongs to the book period."""
        retention = move.iva_retention_id
        if retention.state == 'emitted' and self.date_from <= retention._get_book_date() <= self.date_to:
            return retention
        return self.env['account.retention']

    def _get_retention_values(self, retention, move, sign, breakdown=None):
        """Receipt columns of the book line of a document, and the IVA withheld by rate for the summary:
        the withholding of each tax goes to the classes of its tax in the document."""
        if breakdown is None:
            breakdown = self._get_tax_breakdown(move)
        currency = move.company_currency_id
        lines = retention.retention_line_ids.filtered(lambda line: line.invoice_id == move)
        amounts = dict.fromkeys(WITHHELD_CLASS_KEYS, 0.0)
        for line in lines:
            shares = breakdown['tax_classes'].get(line.tax_id.id)
            if not shares:
                # Lines of older receipts may have no tax: they go with the general rate
                tax_class = self._get_tax_class(line.tax_id, move._get_general_iva_rate()) if line.tax_id else 'general'
                shares = {tax_class: 1.0}
            allocated = 0.0
            for index, (tax_class, share) in enumerate(shares.items()):
                amount = line.retention_amount_company
                part = amount - allocated if index == len(shares) - 1 else currency.round(amount * share)
                allocated += part
                key = f'wh_{tax_class}_amount' if tax_class in ('reduced', 'additional') else 'wh_general_amount'
                amounts[key] += part
        amounts['wh_amount'] = sum(lines.mapped('retention_amount_company'))
        # "or 0.0" keeps credit notes from printing -0,00
        values = {key: sign * amount or 0.0 for key, amount in amounts.items()}
        # The date that places the receipt in the book: on sales, the date it was received
        values.update(wh_number=retention._get_receipt_number(), wh_date=retention._get_book_date())
        return values

    def _prepare_line(self, move):
        partner = move.partner_id.commercial_partner_id
        sign = -1 if move.move_type in REFUND_TYPES else 1
        affected = move._get_affected_invoice()
        line = dict.fromkeys(AMOUNT_KEYS, 0.0)
        line.update({
            'move_id': move.id,
            'company_id': move.company_id.id,
            'retention_only': False,
            # Purchase document of an earlier period booked in this one: an adjustment of previous periods
            'previous_period': self.book_type == 'purchase' and (move.invoice_date or move.date) < self.date_from,
            'date': move.invoice_date or move.date,
            'rif': partner._get_rif(),
            'partner_name': partner.name,
            'person_type': (partner.islr_person_type or '').upper(),
            'invoice_number': '',
            'debit_note_number': '',
            'credit_note_number': '',
            'control_number': move.control_number or '',
            'transaction_type': move._get_fiscal_transaction_type(),
            'affected_invoice': affected._get_fiscal_document_number() if affected else '',
            'import_form': move.import_form_number or '',
            'import_file': move.import_file_number or '',
            'z_report': move.z_report_number or '',
            'export_form': move.export_form_number or '',
            'general_rate': 0.0, 'reduced_rate': 0.0, 'additional_rate': 0.0, 'import_rate': 0.0,
            'sdcf': 0.0,
            'wh_number': '', 'wh_date': False,
        })
        number = move._get_fiscal_document_number()
        if move.move_type in REFUND_TYPES:
            line.update(document_type='credit_note', credit_note_number=number)
        elif move._get_debit_origin():
            line.update(document_type='debit_note', debit_note_number=number)
        else:
            line.update(document_type='invoice', invoice_number=number)
        if move.state == 'cancel':
            return line

        # "or 0.0" keeps credit notes from printing -0,00
        signed = lambda amount: sign * amount or 0.0
        breakdown = self._get_tax_breakdown(move)
        line['total'] = signed(abs(move.amount_total_signed))
        line['exempt'] = signed(breakdown['exempt']['base'])
        line['sdcf'] = signed(breakdown['sdcf']['base'])
        if move.export_form_number:
            # Exports are not taxed: their base goes to the export column
            line['export'], line['exempt'], line['sdcf'] = line['exempt'], 0.0, 0.0
        if move.is_import_invoice:
            # Imports are reported in their own columns, whatever the rate; the summary splits them by rate
            line['import_exempt'], line['exempt'] = line['exempt'], 0.0
            for key in ('general', 'reduced', 'additional'):
                line[f'import_{key}_base'] = signed(breakdown[key]['base'])
                line[f'import_{key}_tax'] = signed(breakdown[key]['tax'])
            line['import_base'] = sum(line[f'import_{key}_base'] for key in ('general', 'reduced', 'additional'))
            line['import_tax'] = sum(line[f'import_{key}_tax'] for key in ('general', 'reduced', 'additional'))
            # One rate column for every import rate: the one of most of the taxed base
            taxed_classes = [key for key in ('general', 'reduced', 'additional') if breakdown[key]['base']]
            line['import_rate'] = breakdown[max(
                taxed_classes, key=lambda key: abs(breakdown[key]['base']),
            )]['rate'] if taxed_classes else 0.0
        else:
            for key in ('general', 'reduced', 'additional'):
                line[f'{key}_base'] = signed(breakdown[key]['base'])
                line[f'{key}_tax'] = signed(breakdown[key]['tax'])
                line[f'{key}_rate'] = breakdown[key]['rate']

        retention = self._get_iva_retention(move)
        if retention:
            line.update(self._get_retention_values(retention, move, sign, breakdown))
        return line

    def _get_previous_period_retention_lines(self, moves):
        """IVA receipts of this period for documents booked in an earlier period."""
        retentions = self.env['account.retention'].search([
            ('company_id', 'child_of', self.company_id.id),
            ('type_retention', '=', 'iva'),
            ('retention_scope', '=', 'customer' if self.book_type == 'sale' else 'supplier'),
            ('state', '=', 'emitted'),
            *self._get_retention_period_domain(),
        ])
        lines = []
        for retention in retentions:
            for move in (retention.invoices_ids - moves).filtered(
                lambda move: not move.exclude_from_book and (not self.journal_ids or move.journal_id in self.journal_ids)
            ):
                # The document was declared in its period: only the receipt, with no amounts nor rates,
                # and the transaction type of the document (02-COMP for notes)
                line = self._prepare_line(move)
                for key in AMOUNT_KEYS + RATE_KEYS + ('sdcf',):
                    line[key] = 0.0
                sign = -1 if move.move_type in REFUND_TYPES else 1
                line.update({
                    'retention_only': True,
                    'previous_period': False,
                    **self._get_retention_values(retention, move, sign),
                })
                lines.append(line)
        return lines

    def _get_book_lines(self):
        self.ensure_one()
        moves = self._get_documents()
        lines = [self._prepare_line(move) for move in moves]
        # Purchase documents of earlier periods go last, in a table of their own
        lines = (
            [line for line in lines if not line['previous_period']]
            + self._get_previous_period_retention_lines(moves)
            + [line for line in lines if line['previous_period']]
        )
        for sequence, line in enumerate(lines, start=1):
            line['sequence'] = sequence
        return lines

    def _get_retention_lines(self):
        """Withholding receipts of every type booked in the period. Invoices excluded from
        the book are left out of the receipts, and receipts with only excluded invoices too."""
        self.ensure_one()
        retentions = self.env['account.retention'].search([
            ('company_id', 'child_of', self.company_id.id),
            ('retention_scope', '=', 'customer' if self.book_type == 'sale' else 'supplier'),
            ('state', '=', 'emitted'),
            *self._get_retention_period_domain(),
        ], order='date_accounting, name')
        values = []
        for retention in retentions:
            invoices = retention.invoices_ids.filtered(
                lambda move: not move.exclude_from_book and (not self.journal_ids or move.journal_id in self.journal_ids)
            )
            if retention.invoices_ids and not invoices:
                continue
            lines = retention.retention_line_ids.filtered(lambda line: line.invoice_id in invoices)
            signed = lambda line, amount: (-1 if line.invoice_id.move_type in REFUND_TYPES else 1) * amount
            values.append({
                'retention_id': retention.id,
                'type_retention': retention.type_retention,
                'state': retention.state,
                'partner_id': retention.partner_id.id,
                'date_accounting': retention.date_accounting,
                'date_emision': retention.date_emision,
                'invoice_numbers': ', '.join(filter(None, (
                    invoice._get_fiscal_document_number() for invoice in invoices
                ))),
                'base_amount': sum(signed(line, line.base_amount_company) for line in lines),
                'retention_amount': sum(signed(line, line.retention_amount_company) for line in lines),
            })
        return values

    def _get_summary_lines(self, lines, retentions):
        self.ensure_one()
        is_sale = self.book_type == 'sale'
        document_labels = {
            'invoice': _('Issued invoices') if is_sale else _('Received invoices'),
            'debit_note': _('Issued debit notes') if is_sale else _('Received debit notes'),
            'credit_note': _('Issued credit notes') if is_sale else _('Received credit notes'),
        }
        summary = []
        for sequence, (document_type, label) in enumerate(document_labels.items()):
            # Annulled documents and receipts of previous periods carry no amounts
            documents = [
                line for line in lines
                if line['document_type'] == document_type
                and not line['retention_only'] and line['transaction_type'] != '03-ANU'
            ]
            total = lambda keys: abs(sum(line[key] for line in documents for key in keys))
            summary.append({
                'section': 'document',
                'sequence': sequence,
                'name': label,
                'document_count': len(documents),
                'base_amount': total(TAXED_BASE_KEYS),
                'tax_amount': total(TAX_KEYS),
                'exempt_amount': total(('exempt', 'import_exempt')) - total(('sdcf',)),
                'sdcf_amount': total(('sdcf',)),
            })
        retention_labels = {
            'iva': _('IVA withholdings'),
            'islr': _('ISLR withholdings'),
            'municipal': _('Municipal withholdings'),
        }
        for sequence, (type_retention, label) in enumerate(retention_labels.items()):
            receipts = [line for line in retentions if line['type_retention'] == type_retention]
            summary.append({
                'section': 'retention',
                'sequence': sequence,
                'name': label,
                'document_count': len(receipts),
                'confirmed_count': len([line for line in receipts if line['state'] == 'emitted']),
                'base_amount': sum(line['base_amount'] for line in receipts),
                'retention_amount': sum(line['retention_amount'] for line in receipts),
            })
        return summary

    @api.model
    def _get_totals(self, lines):
        return {key: sum(line[key] for line in lines) for key in AMOUNT_KEYS}

    def _get_summary(self, lines, adjustment_lines):
        """Summary of the book as the IVA return asks for it: base and tax by kind of operation and rate,
        and on sales the IVA withheld by the buyers on each rate. Purchases add the documents of earlier
        periods (adjustments to their tax credits) and the IVA withheld from the vendors."""
        is_sale = self.book_type == 'sale'
        total = lambda key, rows=lines: sum(line[key] for line in rows)
        if is_sale:
            rows = [
                (_('Internal sales not taxed (exempt / exonerated)'), 'exempt', None, None),
                (_('Export sales'), 'export', None, None),
                (_('Internal sales taxed at the general rate'), 'general_base', 'general_tax', 'wh_general_amount'),
                (_('Internal sales taxed at the general plus additional rate'),
                 'additional_base', 'additional_tax', 'wh_additional_amount'),
                (_('Internal sales taxed at the reduced rate'), 'reduced_base', 'reduced_tax', 'wh_reduced_amount'),
            ]
        else:
            rows = [
                (_('Internal purchases not taxed and/or without right to tax credit'), 'exempt', None, None),
                (_('Imports not taxed and/or without right to tax credit'), 'import_exempt', None, None),
                (_('Internal purchases taxed at the general rate'), 'general_base', 'general_tax', None),
                (_('Internal purchases taxed at the general plus additional rate'),
                 'additional_base', 'additional_tax', None),
                (_('Internal purchases taxed at the reduced rate'), 'reduced_base', 'reduced_tax', None),
                (_('Imports taxed at the general rate'), 'import_general_base', 'import_general_tax', None),
                (_('Imports taxed at the general plus additional rate'),
                 'import_additional_base', 'import_additional_tax', None),
                (_('Imports taxed at the reduced rate'), 'import_reduced_base', 'import_reduced_tax', None),
            ]
        rows = [{
            'label': label,
            'base': total(base_key),
            'tax': total(tax_key) if tax_key else 0.0,
            'withheld': total(withheld_key) if withheld_key else 0.0,
        } for label, base_key, tax_key, withheld_key in rows]
        summary_total = {
            'label': _('Total sales and output tax') if is_sale else _('Total purchases and tax credits of the period'),
            **{key: sum(row[key] for row in rows) for key in ('base', 'tax', 'withheld')},
        }
        extra_rows = []
        if not is_sale:
            extra_rows = [{
                'label': _('Adjustments to the tax credits of previous periods'),
                'base': sum(total(key, adjustment_lines) for key in ('exempt', 'import_exempt') + TAXED_BASE_KEYS),
                'tax': sum(total(key, adjustment_lines) for key in TAX_KEYS),
            }, {
                'label': _('IVA withheld from vendors'),
                'base': None,
                'tax': total('wh_amount', lines + adjustment_lines),
            }]
        return {'show_withheld': is_sale, 'rows': rows, 'total': summary_total, 'extra_rows': extra_rows}

    def _get_section_data(self, company, title, lines):
        """Header, tables and summary of the printed book of a company: the whole book, or one branch."""
        lines = [dict(line) for line in lines]
        period_lines = [line for line in lines if not line['previous_period']]
        adjustment_lines = [line for line in lines if line['previous_period']]
        # Each printed book numbers its operations from 1
        for sequence, line in enumerate(period_lines + adjustment_lines, start=1):
            line['sequence'] = sequence
        partner = company.partner_id
        # The taxpayer type is the one of the legal entity, the root company, whose RIF branches share
        legal_partner = company.root_id.partner_id
        taxpayer_types = dict(legal_partner._fields['contribuyente_seniat']._description_selection(self.env))
        return {
            'title': title,
            'company': company,
            'company_rif': partner._get_rif() or legal_partner._get_rif(),
            'company_address': partner._get_fiscal_address(),
            'taxpayer_type': taxpayer_types.get(legal_partner.contribuyente_seniat, ''),
            'lines': period_lines,
            'totals': self._get_totals(period_lines),
            'adjustment_lines': adjustment_lines,
            'adjustment_totals': self._get_totals(adjustment_lines),
            'summary': self._get_summary(period_lines, adjustment_lines),
        }

    def _get_book_data(self):
        """Printed book, from the lines loaded by the last update: the consolidated book and, when
        asked, one per branch."""
        self.ensure_one()
        is_sale = self.book_type == 'sale'
        title = _('SALES BOOK') if is_sale else _('PURCHASE BOOK')
        lines = [line._get_print_values() for line in self.line_ids]
        sections = [self._get_section_data(self.company_id, title, lines)]
        branches = self.env['res.company'].browse(
            list(dict.fromkeys(line['company_id'] for line in lines if line['company_id']))
        )
        if self.branch_detail and len(branches) > 1:
            # The book company first, then its branches by name
            for branch in branches.sorted(lambda company: (company != self.company_id, company.name)):
                branch_lines = [line for line in lines if line['company_id'] == branch.id]
                sections.append(self._get_section_data(branch, f'{title} - {branch.name}', branch_lines))
        columns = self._get_columns(is_sale)
        amount_indexes = [index for index, column in enumerate(columns) if column[2] == 'amount']
        return {
            'book': self,
            'is_sale': is_sale,
            'columns': columns,
            'column_groups': self._get_column_groups(columns),
            # The totals row: its label over the column before the first amount, cells up to the last one
            'totals_label_index': amount_indexes[0] - 1,
            'totals_end_index': amount_indexes[-1],
            'format_value': self._format_book_value,
            'date_from': self.date_from,
            'date_to': self.date_to,
            'currency': self.company_id.currency_id,
            'sections': sections,
        }

    # ------------------------------------------------------------------
    # Outputs
    # ------------------------------------------------------------------

    def _check_printable(self):
        if any(book.state == 'cancel' for book in self):
            raise UserError(_('A cancelled book cannot be printed.'))
        if not all(self.mapped('last_update')):
            raise UserError(_('Update the book to load its data before printing it.'))

    def action_print_pdf(self):
        self._check_printable()
        return self.env.ref('l10n_ve_dmp.action_report_ve_book').report_action(self)

    def _get_columns(self, is_sale):
        """(header, key, kind, group) of each column, in the order of the printed book. Kind is text,
        date, rate or amount; group is the heading over the columns of the taxed internal operations,
        the imports and the IVA withheld from the vendors."""
        taxed = _('Taxed Internal Sales or Exports') if is_sale else _('Internal Purchases')
        imports = _('Import Purchases')
        withholdings = '' if is_sale else _('Vendor IVA Withholdings')
        columns = [
            (_('Op. No.'), 'sequence', 'text', ''),
            (_('Document Date'), 'date', 'date', ''),
            (_('RIF'), 'rif', 'text', ''),
            (_('Name or Company Name'), 'partner_name', 'text', ''),
            (_('Partner Type'), 'person_type', 'text', ''),
        ]
        if is_sale:
            columns += [
                (_('Export Form No.'), 'export_form', 'text', ''),
                (_('Invoice No.'), 'invoice_number', 'text', ''),
                (_('Control No.'), 'control_number', 'text', ''),
                (_('Z Report No.'), 'z_report', 'text', ''),
                (_('Affected Invoice No.'), 'affected_invoice', 'text', ''),
                (_('Debit Note No.'), 'debit_note_number', 'text', ''),
                (_('Credit Note No.'), 'credit_note_number', 'text', ''),
                (_('Transaction Type'), 'transaction_type', 'text', ''),
                (_('Total Sales incl. IVA'), 'total', 'amount', ''),
                (_('Sales Not Taxed'), 'exempt', 'amount', ''),
                (_('Export Sales'), 'export', 'amount', ''),
            ]
        else:
            columns += [
                (_('Invoice No.'), 'invoice_number', 'text', ''),
                (_('Control No.'), 'control_number', 'text', ''),
                (_('Credit Note No.'), 'credit_note_number', 'text', ''),
                (_('Debit Note No.'), 'debit_note_number', 'text', ''),
                (_('Transaction Type'), 'transaction_type', 'text', ''),
                (_('Affected Invoice No.'), 'affected_invoice', 'text', ''),
                (_('Total Purchases incl. IVA'), 'total', 'amount', ''),
                (_('Purchases without Tax Credit'), 'exempt', 'amount', taxed),
            ]
        columns += [
            (_('Base General Rate'), 'general_base', 'amount', taxed),
            (_('% General'), 'general_rate', 'rate', taxed),
            (_('IVA General Rate'), 'general_tax', 'amount', taxed),
            (_('Base Reduced Rate'), 'reduced_base', 'amount', taxed),
            (_('% Reduced'), 'reduced_rate', 'rate', taxed),
            (_('IVA Reduced Rate'), 'reduced_tax', 'amount', taxed),
            (_('Base Additional Rate'), 'additional_base', 'amount', taxed),
            (_('% Additional'), 'additional_rate', 'rate', taxed),
            (_('IVA Additional Rate'), 'additional_tax', 'amount', taxed),
        ]
        if is_sale:
            columns += [
                (_('IVA Withheld (Buyer)'), 'wh_amount', 'amount', withholdings),
                (_('Withholding Receipt No.'), 'wh_number', 'text', withholdings),
                (_('Receipt Reception Date'), 'wh_date', 'date', withholdings),
            ]
        else:
            columns += [
                (_('Imports without Tax Credit'), 'import_exempt', 'amount', imports),
                (_('Import Base'), 'import_base', 'amount', imports),
                (_('% Import'), 'import_rate', 'rate', imports),
                (_('Import IVA'), 'import_tax', 'amount', imports),
                (_('Import Form No.'), 'import_form', 'text', imports),
                (_('Import File No.'), 'import_file', 'text', imports),
                (_('Withholding Receipt No.'), 'wh_number', 'text', withholdings),
                (_('Receipt Date'), 'wh_date', 'date', withholdings),
                (_('IVA Withheld (Vendor)'), 'wh_amount', 'amount', withholdings),
            ]
        return columns

    @api.model
    def _format_book_value(self, value, kind):
        """Printed value of a cell of the book: amounts as 1.234,56, rates as 16%, dates as dd/mm/yyyy."""
        if kind == 'amount':
            return '{:,.2f}'.format(value or 0.0).replace(',', 'X').replace('.', ',').replace('X', '.')
        if kind == 'rate':
            return '{:g}%'.format(value).replace('.', ',') if value else ''
        if kind == 'date':
            return fields.Date.to_date(value).strftime('%d/%m/%Y') if value else ''
        return '' if value is False or value is None else value

    @api.model
    def _get_column_groups(self, columns):
        """[heading, number of columns] of the row over the headers: consecutive columns of a group share it."""
        groups = []
        for _header, _key, _kind, group in columns:
            if groups and groups[-1][0] == group:
                groups[-1][1] += 1
            else:
                groups.append([group, 1])
        return groups

    def action_export_xlsx(self):
        self.ensure_one()
        self._check_printable()
        data = self._get_book_data()
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        # Same look as the books of DU-CA: yellow headings and totals, plain lines
        heading = {'bold': True, 'valign': 'vcenter', 'bg_color': BOOK_HEADING_COLOR, 'border': 1, 'text_wrap': True}
        centered = {'align': 'center', 'valign': 'vcenter'}
        formats = {
            'title': workbook.add_format({**centered, 'font_size': 20}),
            'string': workbook.add_format({**centered, 'text_wrap': True}),
            'heading': workbook.add_format({**heading, 'align': 'center', 'font_size': 10}),
            'heading_amount': workbook.add_format({**heading, 'num_format': '#,##0.00'}),
            'caption': workbook.add_format({'bold': True}),
            'text': workbook.add_format(centered),
            'date': workbook.add_format({**centered, 'num_format': 'dd/mm/yyyy'}),
            'amount': workbook.add_format({'valign': 'vcenter', 'num_format': '#,##0.00'}),
            'label': workbook.add_format({'valign': 'vcenter'}),
        }
        # One sheet per printed book, the branch ones named after the branch
        sheet_names = set()
        for index, section in enumerate(data['sections']):
            name = base_name = re.sub(r'[\[\]:*?/\\]', ' ', section['company'].name if index else section['title'])[:31]
            counter = 1
            while name.lower() in sheet_names:
                counter += 1
                suffix = f' ({counter})'
                name = base_name[:31 - len(suffix)] + suffix
            sheet_names.add(name.lower())
            self._write_xlsx_section(workbook.add_worksheet(name), data, section, formats)
        workbook.close()

        prefix = _('Sales_Book') if data['is_sale'] else _('Purchase_Book')
        self.write({
            'file_data': base64.b64encode(output.getvalue()),
            'file_name': f'{prefix}_{self.date_from:%Y%m%d}_{self.date_to:%Y%m%d}.xlsx',
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{self._name}/{self.id}/file_data/{self.file_name}?download=true',
            'target': 'self',
        }

    def _write_xlsx_section(self, sheet, data, section, formats):
        """A printed book in a sheet, laid out like the books of DU-CA: the table starts at column B,
        under the company (left) and the title and period (right)."""
        first_col = XLSX_FIRST_COL
        for col, (_header, key, _kind, _group) in enumerate(data['columns'], start=first_col):
            sheet.set_column(col, col, 28 if key == 'partner_name' else 14)
        info = '\n'.join(filter(None, (
            section['company_address'], _('Taxpayer type: %s', section['taxpayer_type']),
        )))
        sheet.merge_range('B3:G3', section['company'].name, formats['title'])
        sheet.merge_range('M3:T3', section['title'], formats['title'])
        sheet.merge_range('B4:G4', section['company_rif'], formats['string'])
        sheet.merge_range('B5:G5', info, formats['string'])
        sheet.set_row(4, 45)
        sheet.merge_range('M4:N4', _('From'), formats['string'])
        sheet.merge_range('O4:P4', data['date_from'].strftime('%d/%m/%Y'), formats['string'])
        sheet.merge_range('Q4:R4', _('To'), formats['string'])
        sheet.merge_range('S4:T4', data['date_to'].strftime('%d/%m/%Y'), formats['string'])
        row = self._write_xlsx_table(sheet, 5, data, section['lines'], section['totals'], formats)
        # The header block and the column headings stay in view
        sheet.freeze_panes(7, 0)

        summary = section['summary']
        is_sale = data['is_sale']
        # Columns of the summary: concept, base, tax and, on sales, the IVA withheld by the buyers
        spans = XLSX_SALE_SUMMARY_SPANS if is_sale else XLSX_PURCHASE_SUMMARY_SPANS
        row += 3
        sheet.set_row(row, 25)
        self._write_xlsx_summary_row(sheet, row, spans, [
            _('Sales Book Summary') if is_sale else _('Purchase Book Summary'),
            _('Taxable Base'),
            _('Output Tax') if is_sale else _('Input Tax'),
            _('IVA Withheld by the Buyer'),
        ], formats['heading'], formats['heading'])
        for values in summary['rows']:
            row += 1
            self._write_xlsx_summary_row(sheet, row, spans, self._get_xlsx_summary_values(values),
                                         formats['label'], formats['amount'])
        for values in [summary['total']] + summary['extra_rows']:
            row += 1
            self._write_xlsx_summary_row(sheet, row, spans, self._get_xlsx_summary_values(values),
                                         formats['heading'], formats['heading_amount'])

        # Purchase documents of earlier periods, after the summary
        if section['adjustment_lines']:
            row += 3
            sheet.write(row, first_col, _('Adjustments to the tax credits of previous periods').upper(),
                        formats['caption'])
            self._write_xlsx_table(
                sheet, row + 1, data, section['adjustment_lines'], section['adjustment_totals'], formats,
                with_groups=False,
            )

    @api.model
    def _write_xlsx_table(self, sheet, row, data, lines, totals, formats, with_groups=True):
        """Group headings (at `row`), column headings, lines and totals of a table of the book.
        Returns the row of the totals."""
        first_col = XLSX_FIRST_COL
        if with_groups:
            sheet.set_row(row, 30)
            col = first_col
            for group, span in data['column_groups']:
                if group and span > 1:
                    sheet.merge_range(row, col, row, col + span - 1, group, formats['heading'])
                elif group:
                    sheet.write(row, col, group, formats['heading'])
                col += span
            row += 1
        sheet.set_row(row, 45)
        for col, (header, _key, _kind, _group) in enumerate(data['columns'], start=first_col):
            sheet.write(row, col, header, formats['heading'])
        for line in lines:
            row += 1
            for col, (_header, key, kind, _group) in enumerate(data['columns'], start=first_col):
                value = line[key]
                if kind == 'date' and value:
                    sheet.write_datetime(row, col, fields.Datetime.to_datetime(value), formats['date'])
                elif kind == 'amount':
                    sheet.write_number(row, col, value or 0.0, formats['amount'])
                elif kind == 'rate' and value:
                    sheet.write_number(row, col, value, formats['amount'])
                else:
                    sheet.write(row, col, '' if value is False or value is None else value, formats['text'])
        # A blank row, then the totals: label over the column before the first amount, up to the last column
        row += 2
        for index, (_header, key, kind, _group) in enumerate(data['columns']):
            col = first_col + index
            if index == data['totals_label_index']:
                sheet.write(row, col, _('TOTALS'), formats['heading'])
            elif index > data['totals_label_index']:
                if kind == 'amount':
                    sheet.write_number(row, col, totals[key], formats['heading_amount'])
                else:
                    sheet.write(row, col, '', formats['heading_amount'])
        return row

    @api.model
    def _get_xlsx_summary_values(self, values):
        return [values['label'], values['base'], values['tax'], values.get('withheld')]

    @api.model
    def _write_xlsx_summary_row(self, sheet, row, spans, values, label_format, value_format):
        """A row of the summary: each value over its (first, last) columns."""
        for index, ((first, last), value) in enumerate(zip(spans, values)):
            cell_format = label_format if index == 0 else value_format
            if value is None:
                value = ''
            if first == last:
                sheet.write(row, first, value, cell_format)
            else:
                sheet.merge_range(row, first, row, last, value, cell_format)


class AccountVeBookLine(models.Model):
    _name = 'account.ve.book.line'
    _description = 'Fiscal Book Line'
    _order = 'book_id, sequence, id'

    book_id = fields.Many2one('account.ve.book', string='Book', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='book_id.company_id.currency_id', store=True)
    sequence = fields.Integer(string='Op. No.')
    move_id = fields.Many2one('account.move', string='Document', index='btree_not_null')
    document_type = fields.Selection(
        [('invoice', 'Invoice'), ('debit_note', 'Debit Note'), ('credit_note', 'Credit Note')],
        string='Document Type',
    )
    retention_only = fields.Boolean(
        string='Previous Period Document',
        help='Document of an earlier period listed only for its IVA withholding receipt of this period.',
    )
    previous_period = fields.Boolean(
        string='Previous Period Adjustment',
        help='Purchase document of an earlier period booked in this one: its tax credit is an adjustment '
             'of previous periods, listed in a table of its own.',
    )
    company_id = fields.Many2one(
        'res.company', string='Branch', help='Company of the document: the one of the book or one of its branches.',
    )
    date = fields.Date(string='Document Date')
    rif = fields.Char(string='RIF')
    partner_name = fields.Char(string='Name or Company Name')
    person_type = fields.Char(string='Partner Type')
    invoice_number = fields.Char(string='Invoice No.')
    debit_note_number = fields.Char(string='Debit Note No.')
    credit_note_number = fields.Char(string='Credit Note No.')
    control_number = fields.Char(string='Control No.')
    transaction_type = fields.Char(string='Transaction Type')
    affected_invoice = fields.Char(string='Affected Invoice No.')
    import_form = fields.Char(string='Import Form No.')
    import_file = fields.Char(string='Import File No.')
    z_report = fields.Char(string='Z Report No.')
    export_form = fields.Char(string='Export Form No.')
    total = fields.Monetary(string='Total incl. IVA')
    exempt = fields.Monetary(string='Not Taxed / without Tax Credit')
    sdcf = fields.Monetary(string='Without Tax Credit (SDCF)')
    export = fields.Monetary(string='Export Sales')
    general_base = fields.Monetary(string='Base General Rate')
    general_rate = fields.Float(string='% General', digits=(16, 2))
    general_tax = fields.Monetary(string='IVA General Rate')
    reduced_base = fields.Monetary(string='Base Reduced Rate')
    reduced_rate = fields.Float(string='% Reduced', digits=(16, 2))
    reduced_tax = fields.Monetary(string='IVA Reduced Rate')
    additional_base = fields.Monetary(string='Base Additional Rate')
    additional_rate = fields.Float(string='% Additional', digits=(16, 2))
    additional_tax = fields.Monetary(string='IVA Additional Rate')
    import_base = fields.Monetary(string='Import Base')
    import_rate = fields.Float(string='% Import', digits=(16, 2))
    import_tax = fields.Monetary(string='Import IVA')
    import_exempt = fields.Monetary(string='Imports without Tax Credit')
    # The import columns by rate, for the summary
    import_general_base = fields.Monetary(string='Import Base General Rate')
    import_general_tax = fields.Monetary(string='Import IVA General Rate')
    import_reduced_base = fields.Monetary(string='Import Base Reduced Rate')
    import_reduced_tax = fields.Monetary(string='Import IVA Reduced Rate')
    import_additional_base = fields.Monetary(string='Import Base Additional Rate')
    import_additional_tax = fields.Monetary(string='Import IVA Additional Rate')
    wh_number = fields.Char(string='Withholding Receipt No.')
    wh_date = fields.Date(string='Receipt Date')
    wh_amount = fields.Monetary(string='IVA Withheld')
    # The IVA withheld by rate, for the summary of the sales book
    wh_general_amount = fields.Monetary(string='IVA Withheld General Rate')
    wh_reduced_amount = fields.Monetary(string='IVA Withheld Reduced Rate')
    wh_additional_amount = fields.Monetary(string='IVA Withheld Additional Rate')

    def _get_print_values(self):
        self.ensure_one()
        values = {key: self[key] for key in PRINT_KEYS}
        values.update({key: self[key] or '' for key in TEXT_KEYS})
        values.update(company_id=self.company_id.id, previous_period=self.previous_period)
        return values

    def action_open_move(self):
        self.ensure_one()
        return self.move_id._get_records_action()


class AccountVeBookRetention(models.Model):
    _name = 'account.ve.book.retention'
    _description = 'Fiscal Book Withholding'
    _order = 'book_id, date_accounting, id'

    book_id = fields.Many2one('account.ve.book', string='Book', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='book_id.company_id.currency_id', store=True)
    retention_id = fields.Many2one('account.retention', string='Withholding Receipt', index='btree_not_null')
    code = fields.Char(related='retention_id.code')
    type_retention = fields.Selection(
        [('iva', 'IVA'), ('islr', 'ISLR'), ('municipal', 'Municipal')], string='Withholding Type',
    )
    state = fields.Selection(
        [('draft', 'Draft'), ('emitted', 'Emitted'), ('cancel', 'Cancelled')], string='Status',
    )
    partner_id = fields.Many2one('res.partner', string='Partner')
    date_accounting = fields.Date(string='Accounting Date')
    date_emision = fields.Date(string='Emission Date')
    invoice_numbers = fields.Char(string='Invoices')
    base_amount = fields.Monetary(string='Taxable Base')
    retention_amount = fields.Monetary(string='Withheld Amount')

    def action_open_retention(self):
        self.ensure_one()
        return self.retention_id._get_records_action()


class AccountVeBookSummary(models.Model):
    _name = 'account.ve.book.summary'
    _description = 'Fiscal Book Summary'
    _order = 'book_id, section, sequence, id'

    book_id = fields.Many2one('account.ve.book', string='Book', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='book_id.company_id.currency_id', store=True)
    section = fields.Selection(
        [('document', 'Documents'), ('retention', 'Withholdings')], string='Section', required=True,
    )
    sequence = fields.Integer()
    name = fields.Char(string='Concept', required=True)
    document_count = fields.Integer(string='Found')
    confirmed_count = fields.Integer(string='Confirmed')
    base_amount = fields.Monetary(string='Taxable Base')
    tax_amount = fields.Monetary(string='IVA')
    exempt_amount = fields.Monetary(string='Exempt')
    sdcf_amount = fields.Monetary(string='SDCF')
    retention_amount = fields.Monetary(string='Withheld')


class ReportAccountVeBook(models.AbstractModel):
    _name = 'report.l10n_ve_dmp.report_ve_book'
    _description = 'Purchase / Sales Book Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        books = self.env['account.ve.book'].browse(docids)
        return {
            'doc_ids': docids,
            'doc_model': 'account.ve.book',
            'docs': books,
            'books_data': [book._get_book_data() for book in books],
        }
