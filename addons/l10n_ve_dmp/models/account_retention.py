import logging
from datetime import timedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

from .account_tax_group import IVA_WITHHELD_TAG, VAT_TYPES


_logger = logging.getLogger(__name__)

SALE_TYPES = ('out_invoice', 'out_refund', 'out_debit', 'out_contingence')
REFUND_TYPES = ('out_refund', 'in_refund')

# Tarifa N° 2 (Decreto 1.808, art. 9, parágrafo primero) accumulates "los enriquecimientos netos acumulados"
# of the listed numerals: one accumulation per beneficiary for all its Tarifa N° 2 concepts (literal reading).
# True keeps one accumulation per concept, which withholds less (each one starts again at 15 %).
TARIFA_2_BY_CONCEPT = False

# (type_retention, is_sale) -> res.company journal field
RETENTION_JOURNAL_FIELD = {
    ('iva', True): 'journal_vat_sale_id',
    ('iva', False): 'journal_vat_purchase_id',
    ('islr', True): 'journal_islr_sale_id',
    ('islr', False): 'journal_islr_purchase_id',
    ('municipal', True): 'journal_muni_sale_id',
    ('municipal', False): 'journal_muni_purchase_id',
}

# (type_retention, is_sale) -> res.partner field with the partner's own withholding account
PARTNER_ACCOUNT_FIELD = {
    ('iva', True): 'iva_sale_account_id',
    ('iva', False): 'iva_purchase_account_id',
    ('islr', True): 'islr_sale_account_id',
    ('islr', False): 'islr_purchase_account_id',
    ('municipal', True): 'muni_account',
    ('municipal', False): 'muni_account',
}

# (type_retention, is_sale) -> res.company field with the withholding account, when the partner has none
RETENTION_ACCOUNT_FIELD = {
    ('iva', True): 'account_vat_sale_id',
    ('iva', False): 'account_vat_purchase_id',
    ('islr', True): 'account_islr_sale_id',
    ('islr', False): 'account_islr_purchase_id',
    ('municipal', True): 'account_muni_sale_id',
    ('municipal', False): 'account_muni_purchase_id',
}

# Numbering of the receipts the company issues: (sequence code, prefix, padding).
# IVA follows Providencia SNAT/2025/000054: year and month (AAAAMM) + 8 digit sequence.
RETENTION_SEQUENCE = {
    'iva': ('account.retention.iva', '%(year)s%(month)s', 8),
    'islr': ('account.retention.islr', 'ISLR-%(year)s%(month)s', 8),
    'municipal': ('account.retention.municipal', 'MUN-%(year)s%(month)s', 8),
}

# What an emitted or cancelled receipt keeps as it was emitted
LOCKED_FIELDS = {
    'name', 'code', 'company_id', 'type_retention', 'type', 'partner_id', 'invoices_ids',
    'date_emision', 'date_accounting', 'currency_id', 'journal_id', 'move_id',
    'retention_line_ids',
}


class AccountRetention(models.Model):
    _name = 'account.retention'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Withholding Receipt'
    _order = 'date_emision desc, id desc'
    _check_company_auto = True
    _rec_names_search = ('name', 'code')

    # Legal number of the receipts the company issues, taken when emitted: drafts have none
    name = fields.Char(string='Number', copy=False, readonly=True, index=True, tracking=True)
    name_placeholder = fields.Char(string='Next Number', compute='_compute_name_placeholder')

    # Receipts the company issues: the legal number. Receipts customers issue: their own number.
    code = fields.Char(string='Control Code', copy=False, index=True, tracking=True)
    company_id = fields.Many2one(
        'res.company', string='Company', required=True,
        default=lambda self: self.env.company, index=True,
    )
    state = fields.Selection(
        [('draft', 'Draft'), ('emitted', 'Emitted'), ('cancel', 'Cancelled')],
        string='Status', default='draft', required=True, copy=False, index=True, tracking=True,
    )
    type_retention = fields.Selection(
        [('iva', 'IVA'), ('islr', 'ISLR'), ('municipal', 'Municipal')],
        string='Withholding Type', required=True, index=True,
    )
    type = fields.Selection(
        [
            ('out_invoice', 'Out invoice'),
            ('in_invoice', 'In invoice'),
            ('out_refund', 'Out refund'),
            ('in_refund', 'In refund'),
            ('out_debit', 'Out debit'),
            ('in_debit', 'In debit'),
            ('out_contingence', 'Out contingence'),
            ('in_contingence', 'In contingence'),
        ],
        string='Document Type', required=True, index=True,
    )
    retention_scope = fields.Selection(
        [('supplier', 'Withheld from vendor'), ('customer', 'Withheld by customer')],
        string='Withholding Scope', compute='_compute_retention_scope', store=True, precompute=True,
    )
    partner_id = fields.Many2one(
        'res.partner', string='Partner', required=True, index=True,
        check_company=True, tracking=True,
    )
    invoices_ids = fields.Many2many(
        'account.move', 'account_retention_move_rel', 'retention_id', 'move_id',
        string='Invoices', check_company=True,
    )
    date_emision = fields.Date(
        string='Emission Date', required=True,
        default=fields.Date.context_today, index=True, tracking=True,
    )
    date_accounting = fields.Date(
        string='Accounting Date', required=True,
        default=fields.Date.context_today, tracking=True,
        help='Date of the journal entry; set to the entry date when the receipt is emitted.',
    )
    date_delivery = fields.Date(
        string='Delivery Date', copy=False, tracking=True,
        help='Date the receipt was delivered to the vendor (Providencia SNAT/2025/000054, art. 16). '
             'Set when the receipt is sent by email.',
    )
    date_reception = fields.Date(
        string='Reception Date', copy=False, tracking=True,
        help='Receipts issued by customers: date the receipt was received. The sales book records the '
             'receipt in the period of this date (of the emission date when it is empty).',
    )
    auto_created = fields.Boolean(
        copy=False, readonly=True,
        help='Draft created when the vendor bill was posted: it takes the emission date of the day it is emitted.',
    )
    currency_id = fields.Many2one(
        'res.currency', string='Currency', required=True,
        default=lambda self: self.env.company.currency_id,
    )
    journal_id = fields.Many2one(
        'account.journal', string='Journal', check_company=True,
        domain="[('company_id', 'parent_of', company_id)]",
    )
    move_id = fields.Many2one(
        'account.move', string='Journal Entry', copy=False, readonly=True,
        check_company=True,
    )
    retention_line_ids = fields.One2many(
        'account.retention.line', 'retention_id', string='Withholding Lines',
        copy=True,
    )
    total_invoice_amount = fields.Monetary(
        string='Total Invoices', compute='_compute_totals', store=True,
        currency_field='currency_id', readonly=True,
    )
    total_iva_amount = fields.Monetary(
        string='Total IVA', compute='_compute_totals', store=True,
        currency_field='currency_id', readonly=True,
    )
    total_retention_amount = fields.Monetary(
        string='Total Withheld', compute='_compute_totals', store=True,
        currency_field='currency_id', readonly=True,
    )
    cancellation_reason = fields.Char(string='Cancellation Reason', copy=False)
    # Last reminder sent to the partner while the receipt is a draft (see _cron_send_reminders)
    reminder_sent_date = fields.Date(string='Last Reminder Sent', copy=False, readonly=True)
    note = fields.Text(string='Notes')

    _account_retention_name_company_uniq = models.Constraint(
        'unique(company_id, name)',
        'The withholding receipt number must be unique per company.',
    )
    # Per partner: receipts issued by customers carry their own numbering
    _account_retention_code_partner_uniq = models.Constraint(
        'unique(company_id, partner_id, code)',
        'The withholding control code must be unique per partner.',
    )

    @api.depends('type')
    def _compute_retention_scope(self):
        for retention in self:
            retention.retention_scope = 'customer' if retention.type in SALE_TYPES else 'supplier'

    @api.model
    def _get_retention_journal(self, company, type_retention, is_sale):
        # A branch without its own journal uses the one of the closest parent company
        field_name = RETENTION_JOURNAL_FIELD[(type_retention, is_sale)]
        # The user may have no access to the parent company (hence sudo)
        journal = next(
            (c[field_name] for c in reversed(company.sudo().parent_ids) if c[field_name]),
            self.env['account.journal'],
        ).with_env(self.env)
        if not journal:
            raise UserError(_(
                'Debe configurar el Diario para la retención de %s en la pestaña Localización Venezuela de la compañía.',
                type_retention.upper(),
            ))
        return journal

    def _get_withholding_account(self):
        """Withholding account of the partner when it has one, else the one of the company settings."""
        self.ensure_one()
        partner = self.partner_id.commercial_partner_id.sudo()
        is_sale = self.retention_scope == 'customer'
        field_name = PARTNER_ACCOUNT_FIELD[(self.type_retention, is_sale)]
        # Company dependent accounts: a branch without its own uses the one of the closest parent
        # company, which the user may have no access to (hence sudo)
        partner_accounts = (partner.with_company(company)[field_name] for company in reversed(self.company_id.sudo().parent_ids))
        partner_account = next(filter(None, partner_accounts), self.env['account.account']).with_env(self.env).filtered_domain(
            self.env['account.account']._check_company_domain(self.company_id)
        )
        if partner_account:
            return partner_account
        # A branch without its own uses the one of the closest parent company, as with the journals
        account_field = RETENTION_ACCOUNT_FIELD[(self.type_retention, is_sale)]
        account = next(
            (company[account_field] for company in reversed(self.company_id.sudo().parent_ids) if company[account_field]),
            self.env['account.account'],
        ).with_env(self.env)
        if not account:
            raise UserError(_(
                'Debe indicar la cuenta de retención de %s en el contacto (pestaña Retenciones) '
                'o en la compañía (pestaña Localización Venezuela).',
                self.type_retention.upper(),
            ))
        return account

    def write(self, vals):
        locked = LOCKED_FIELDS.intersection(vals)
        if locked and self.filtered(lambda retention: retention.state != 'draft'):
            raise UserError(_(
                'Emitted or cancelled withholding receipts cannot be changed (%s). '
                'Cancel the receipt and generate a new one from the invoice.',
                ', '.join(sorted(self._fields[name]._description_string(self.env) for name in locked)),
            ))
        # The reception date placed the entry in the IVA return, and the entry does not follow it anymore
        if 'date_reception' in vals and self.filtered(
            lambda retention: retention.state != 'draft' and retention._is_withheld_iva()
            and retention.date_reception != fields.Date.to_date(vals['date_reception'])
        ):
            raise UserError(_(
                'The reception date of an emitted customer IVA withholding receipt cannot be changed: it decides '
                'the period of the IVA return. Cancel the receipt and register it again.'
            ))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_emitted(self):
        if self.filtered(lambda retention: retention.state == 'emitted'):
            raise UserError(_('Emitted withholding receipts cannot be deleted; cancel them first.'))
        # Fiscal books sent for approval show the number of the receipts they list (of any company of the group)
        books = self.env['account.ve.book.retention'].sudo().search([
            ('retention_id', 'in', self.ids),
            ('book_id.state', 'in', ('to_approve', 'approved')),
        ]).book_id
        if books:
            raise UserError(_(
                'These withholding receipts are listed in fiscal books pending approval or approved (%s). '
                'Set those books back to analysis before deleting the receipts.',
                ', '.join(books.mapped('name')),
            ))

    def unlink(self):
        # The invoices and the reversed entry keep the trace of the number of a deleted cancelled receipt
        for retention in self.filtered(lambda retention: retention.state == 'cancel'):
            body = _(
                '%(type)s withholding receipt %(number)s was deleted. It had been cancelled: %(reason)s',
                type=retention.type_retention.upper(),
                number=retention.display_name,
                reason=retention.cancellation_reason or '-',
            )
            for record in retention.invoices_ids | retention.move_id:
                record.message_post(body=body, subtype_xmlid='mail.mt_note')
        return super().unlink()

    @api.depends(
        'currency_id', 'invoices_ids.amount_total', 'invoices_ids.amount_total_signed',
        'invoices_ids.currency_id', 'retention_line_ids.iva_amount', 'retention_line_ids.retention_amount',
    )
    def _compute_totals(self):
        for retention in self:
            retention.total_invoice_amount = sum(
                invoice._convert_to_retention_currency(
                    invoice.amount_total, abs(invoice.amount_total_signed), retention.currency_id,
                )
                for invoice in retention.invoices_ids
            )
            # The IVA of the receipt lines, not the invoices' amount_tax that holds other taxes too
            retention.total_iva_amount = sum(retention.retention_line_ids.mapped('iva_amount'))
            retention.total_retention_amount = sum(retention.retention_line_ids.mapped('retention_amount'))

    def _get_receipt_number(self):
        """Number of the receipt as the withheld party knows it: the legal number of the receipts
        the company issues, the customer's own number for the receipts customers issue."""
        self.ensure_one()
        return self.code if self.retention_scope == 'customer' else self.name

    def _get_book_date(self):
        """Date that places the receipt in the purchase / sales book: its emission date, or for the
        receipts customers issue, the date it was received (the emission date when it is empty)."""
        self.ensure_one()
        if self.retention_scope == 'customer' and self.date_reception:
            return self.date_reception
        return self.date_emision

    @api.depends('name', 'code', 'retention_scope')
    def _compute_display_name(self):
        for retention in self:
            number = retention._get_receipt_number()
            retention.display_name = number or (
                _('Draft (* %s)', retention._origin.id) if retention._origin.id else _('Draft')
            )

    @api.depends('state', 'retention_scope', 'type_retention', 'company_id', 'date_emision')
    def _compute_name_placeholder(self):
        """Drafts of the receipts the company issues show the legal number that follows, without
        taking it: the number is only taken when the receipt is emitted."""
        for retention in self:
            retention.name_placeholder = False
            if retention.state != 'draft' or retention.retention_scope != 'supplier' or not retention.type_retention:
                continue
            _code, prefix, padding = RETENTION_SEQUENCE[retention.type_retention]
            sequence = retention._get_legal_sequence(create=False) or self.env['ir.sequence'].sudo().new({
                'prefix': prefix, 'padding': padding,
            })
            date = retention.date_emision or fields.Date.context_today(retention)
            retention.name_placeholder = sequence.with_context(ir_sequence_date=date).get_next_char(
                sequence.number_next_actual or 1
            )

    @api.constrains('partner_id', 'invoices_ids')
    def _check_invoice_partners(self):
        for retention in self:
            invalid_invoices = retention.invoices_ids.filtered(
                lambda move: move.partner_id.commercial_partner_id != retention.partner_id.commercial_partner_id
            )
            if invalid_invoices:
                raise ValidationError(_('All invoices must belong to the selected partner.'))

    def _create_retention_account_move(self):
        for retention in self:
            if retention.move_id or not retention.retention_line_ids:
                continue

            total_amount = retention.total_retention_amount
            if retention.currency_id.is_zero(total_amount):
                raise UserError(_('El monto total a retener debe ser mayor a cero.'))

            company = retention.company_id
            is_sale = retention.type in SALE_TYPES
            is_refund = retention.type in REFUND_TYPES

            # 1. Determine Journal
            journal = retention.journal_id or self._get_retention_journal(
                company, retention.type_retention, is_sale,
            )

            # 2. Determine Withholding Account
            wh_account = retention._get_withholding_account()

            # 3. Partner side: the withholding settles the receivable / payable of the invoice,
            # debited on purchases and credited on sales (the other way round for refunds)
            partner = retention.partner_id
            partner_sign = 1 if is_sale == is_refund else -1
            company_currency = company.currency_id
            move_ref = _('Retención %s - %s', retention.type_retention.upper(), retention._get_receipt_number())

            # 4. One partner line per invoice in the invoice currency, so each one reconciles at the rate
            # the invoice was booked with whatever the date of the receipt; the amounts in company
            # currency are the ones of the lines, taken from the invoice
            invoice_lines = []
            line_commands = []
            for invoice, lines in retention.retention_line_ids.grouped('invoice_id').items():
                receivable_payable = invoice.line_ids.filtered(
                    lambda line: line.account_id.account_type in ('asset_receivable', 'liability_payable')
                )
                partner_account = receivable_payable.account_id[:1] or (
                    partner.with_company(company).property_account_receivable_id if is_sale
                    else partner.with_company(company).property_account_payable_id
                )
                if not partner_account:
                    raise UserError(_('El contacto no tiene configurada una cuenta cobrable/pagable.'))
                balance = sum(lines.mapped('retention_amount_company'))
                if company_currency.is_zero(balance):
                    continue
                # Rounded once from the Bs amount, so it stays within Odoo's reconciliation tolerance
                amount_currency = invoice.currency_id.round(balance / invoice._get_company_currency_rate())
                invoice_lines.append((invoice, receivable_payable))
                line_commands.append(Command.create({
                    'name': move_ref,
                    'account_id': partner_account.id,
                    'partner_id': partner.id,
                    'currency_id': invoice.currency_id.id,
                    'amount_currency': partner_sign * amount_currency,
                    'balance': partner_sign * balance,
                }))

            # 5. Withholding side, in the receipt currency
            amount_company = retention._get_company_total()
            line_commands.append(Command.create({
                'name': move_ref,
                'account_id': wh_account.id,
                'partner_id': partner.id,
                'currency_id': retention.currency_id.id,
                'amount_currency': -partner_sign * (
                    amount_company if retention.currency_id == company_currency else total_amount
                ),
                'balance': -partner_sign * amount_company,
                'tax_tag_ids': [Command.set(retention._get_withheld_iva_tags().ids)],
            }))

            move = self.env['account.move'].create({
                'move_type': 'entry',
                'journal_id': journal.id,
                'date': retention._get_entry_date(),
                'ref': move_ref,
                'partner_id': partner.id,
                'line_ids': line_commands,
            })
            move.action_post()
            # Posting moves the date out of a locked period: the receipt keeps the entry's date
            retention.write({
                'move_id': move.id,
                'journal_id': journal.id,
                'date_accounting': move.date,
            })

            # Reconcile each partner line with the receivable / payable of its own invoice
            # (the partner lines are created, hence ordered, like invoice_lines). A failure stops
            # the emission: an unreconciled withholding would let the invoice be paid in full.
            # A credit note already settled against its invoice leaves the line open, to settle later.
            partner_move_lines = (move.line_ids - move.line_ids.filtered(lambda line: line.account_id == wh_account)).sorted('id')
            for (invoice, receivable_payable), partner_move_line in zip(invoice_lines, partner_move_lines):
                open_lines = receivable_payable.filtered(
                    lambda line: line.account_id == partner_move_line.account_id and not line.reconciled
                )
                if open_lines:
                    (partner_move_line | open_lines).reconcile()

    def _is_withheld_iva(self):
        """IVA a customer withholds from the company: the one the company deducts from its tax."""
        self.ensure_one()
        return self.type_retention == 'iva' and self.retention_scope == 'customer'

    def _get_entry_date(self):
        """Date of the journal entry. The IVA return counts the withheld IVA by this date, so it is the one that
        places the receipt in the sales book: the period the company received it."""
        self.ensure_one()
        if self._is_withheld_iva():
            return self._get_book_date()
        return self.date_accounting or self.date_emision or fields.Date.context_today(self)

    def _get_withheld_iva_tags(self):
        """Grid of the IVA return for the withholding line of the entry (IVA_WITHHELD_TAG). The tax return and
        the reversal of a cancelled receipt read it from there, as with any grid."""
        self.ensure_one()
        Tag = self.env['account.account.tag']
        venezuela = self.env.ref('base.ve', raise_if_not_found=False)
        if not self._is_withheld_iva() or not venezuela:
            return Tag
        tags = Tag._get_tax_tags(IVA_WITHHELD_TAG, venezuela.id)
        if not tags:
            _logger.warning(
                'Tax grid %s of the IVA return missing: %s stays out of the report. Upgrade l10n_ve_dmp to '
                'create it again.', IVA_WITHHELD_TAG, self.display_name,
            )
        return tags

    @api.onchange('date_reception', 'date_emision')
    def _onchange_date_reception(self):
        if self.state == 'draft' and self._is_withheld_iva():
            self.date_accounting = self._get_book_date()

    def _get_legal_sequence(self, create=True):
        """Sequence of the receipts issued to vendors, created on first use. One per RIF: branches
        number with their root company. No gaps: a failed emission gives its number back."""
        self.ensure_one()
        code, prefix, padding = RETENTION_SEQUENCE[self.type_retention]
        company = self.company_id.root_id
        sequence = self.env['ir.sequence'].sudo().search([
            ('code', '=', code), ('company_id', '=', company.id),
        ], limit=1)
        if not sequence and create:
            sequence = self.env['ir.sequence'].sudo().create({
                'name': _('Withholding receipts %(type)s - %(company)s',
                          type=self.type_retention.upper(), company=company.name),
                'code': code,
                'prefix': prefix,
                'padding': padding,
                'implementation': 'no_gap',
                'company_id': company.id,
            })
        return sequence

    def _assign_legal_number(self):
        """Receipts the company issues get their legal number when emitted, with the year and month of
        their emission date. Receipts issued by customers carry the customer's number in the control code."""
        for retention in self.filtered(lambda r: r.retention_scope == 'supplier'):
            # Without date ranges the sequence formats its prefix with ir_sequence_date, else with today
            number = retention._get_legal_sequence().with_context(ir_sequence_date=retention.date_emision).next_by_id()
            values = {'name': number}
            if not retention.code:
                values['code'] = number
            retention.write(values)

    def _check_can_emit(self):
        """What the emission needs, checked before the legal number is taken."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Only draft withholding receipts can be emitted.'))
        if not self.retention_line_ids:
            raise UserError(_('Add at least one withholding line before emitting the receipt.'))
        # A receipt withholds on invoices already issued: it cannot be dated before them, nor take a
        # number of an earlier month than the receipts emitted for later invoices
        invoice_dates = [invoice.invoice_date or invoice.date for invoice in self.invoices_ids]
        latest_invoice_date = max(filter(None, invoice_dates), default=False)
        if latest_invoice_date and self.date_emision < latest_invoice_date:
            raise UserError(_(
                'The emission date of the withholding receipt (%(date)s) cannot be before the date of its '
                'invoices (%(invoice_date)s).',
                date=format_date(self.env, self.date_emision),
                invoice_date=format_date(self.env, latest_invoice_date),
            ))
        if self.retention_scope == 'customer' and self.date_reception and self.date_reception < self.date_emision:
            raise UserError(_(
                'The reception date of the withholding receipt (%(reception)s) cannot be before its emission '
                'date (%(date)s).',
                reception=format_date(self.env, self.date_reception),
                date=format_date(self.env, self.date_emision),
            ))
        if self.retention_scope == 'customer' and not self.code:
            raise UserError(_('Enter the number of the receipt issued by the customer before registering it.'))
        # Posting would move the entry out of the locked period, and the IVA return apart from the sales book
        if self._is_withheld_iva():
            locks = self.company_id._get_violated_lock_dates(self._get_book_date(), True, self.journal_id)
            if locks:
                raise UserError(_(
                    'The reception date of the withholding receipt (%(date)s) is in a period already locked, until '
                    '%(lock)s. A receipt received after that return was filed goes in the period it was received: '
                    'enter that date.',
                    date=format_date(self.env, self._get_book_date()),
                    lock=format_date(self.env, locks[-1][0]),
                ))
        incomplete = self.retention_line_ids.filtered(
            lambda line: line.islr_rate_id.tariff == 'tarifa_2' and not line.retention_rate
        )
        if incomplete:
            raise UserError(_(
                'Complete the Tarifa N° 2 lines (%s): enter the rate of the bracket and the subtrahend that give '
                'the withholding on what was paid to this beneficiary in the fiscal year, minus what was already withheld.',
                ', '.join(incomplete.mapped('note')),
            ))
        not_posted = self.invoices_ids.filtered(lambda move: move.state != 'posted')
        if not_posted:
            raise UserError(_(
                'The invoices must be posted to emit the withholding: %s.', ', '.join(not_posted.mapped('display_name')),
            ))
        # In the invoice currency, as the partner line of the entry (a residual in Bs moves with
        # the rate of each payment). Not for credit notes: posting one reconciles it with its invoice.
        for invoice, lines in self.retention_line_ids.grouped('invoice_id').items():
            if invoice.move_type in REFUND_TYPES:
                continue
            currency = invoice.currency_id
            withheld = currency.round(sum(lines.mapped('retention_amount_company')) / invoice._get_company_currency_rate())
            # Payments registered without a journal entry (until the bank statement reconciles them)
            # leave the residual untouched: they are owed amounts already paid all the same
            unposted_payments = invoice.matched_payment_ids.filtered(
                lambda payment: not payment.move_id and payment.state in ('paid', 'reconciled')
            )
            residual = abs(invoice.amount_residual) - sum(
                payment.currency_id._convert(payment.amount, currency, invoice.company_id, payment.date)
                for payment in unposted_payments
            )
            if currency.compare_amounts(withheld, residual) > 0:
                raise UserError(_(
                    'The withholding of %(invoice)s (%(withheld)s) is more than what is still owed on it '
                    '(%(residual)s). If it was paid in full, unreconcile the payment before withholding.',
                    invoice=invoice.display_name,
                    withheld=currency.format(withheld),
                    residual=currency.format(residual),
                ))

    def action_emit(self):
        today = fields.Date.context_today(self)
        for retention in self:
            # A draft created when the bill was posted is emitted with the date it is actually issued
            if retention.auto_created and retention.state == 'draft' and retention.date_emision < today:
                retention.write({'date_emision': today, 'date_accounting': today})
            # Tarifa N° 2 again at the emission: with the receipts emitted until now, whatever the draft order
            if retention.state == 'draft':
                retention.retention_line_ids._compute_tarifa_2()
            retention._check_can_emit()
            retention._assign_legal_number()
            retention._create_retention_account_move()
            retention.state = 'emitted'

    def action_recompute_tarifa_2(self):
        """Tarifa N° 2 lines computed again from the accumulated amounts, discarding changes made by hand."""
        lines = self.filtered(lambda retention: retention.state == 'draft').retention_line_ids.filtered(
            lambda line: line.islr_rate_id.tariff == 'tarifa_2'
        )
        lines.with_context(tarifa_2_compute=True).write({'t2_manual': False})
        lines._compute_tarifa_2()

    def action_send_email(self):
        """Mail composer with the receipt attached. The delivery date is set first, so the attached
        receipt shows it."""
        self.ensure_one()
        if self.state == 'emitted' and not self.date_delivery:
            self.date_delivery = fields.Date.context_today(self)
        template = self.env.ref('l10n_ve_dmp.mail_template_account_retention', raise_if_not_found=False)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Send Withholding Receipt'),
            'res_model': 'mail.compose.message',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_model': self._name,
                'default_res_ids': self.ids,
                'default_template_id': template.id if template else False,
                'default_composition_mode': 'comment',
                'mark_retention_as_delivered': True,
            },
        }

    @api.model
    def _cron_send_reminders(self):
        """Reminder to the partners of the draft receipts, as set in the company (Recordatorio): on the 15th for
        the first half of the month and on the last day for the second half."""
        today = fields.Date.context_today(self)
        periods = []
        if today.day == 15:
            periods.append('first')
        if (today + timedelta(days=1)).day == 1:
            periods.append('second')
        template = self.env.ref('l10n_ve_dmp.mail_template_account_retention_reminder', raise_if_not_found=False)
        if not periods or not template:
            return
        drafts = self.search([
            ('state', '=', 'draft'),
            ('company_id.retention_reminder', '!=', False),
            ('partner_id.email', '!=', False),
        ])
        for retention in drafts:
            reminder = retention.company_id.retention_reminder
            for period in periods:
                if reminder not in (period, 'both'):
                    continue
                period_start = today.replace(day=1) if period == 'first' else today.replace(day=16)
                # Once per half month: a receipt reminded in the first half is reminded again in the second
                if retention.reminder_sent_date and retention.reminder_sent_date >= period_start:
                    continue
                template.send_mail(retention.id, force_send=False)
                retention.reminder_sent_date = today

    def message_post(self, **kwargs):
        if self.env.context.get('mark_retention_as_delivered'):
            self.filtered(lambda retention: retention.state == 'emitted' and not retention.date_delivery).write({
                'date_delivery': fields.Date.context_today(self),
            })
        return super().message_post(**kwargs)

    def _get_company_total(self):
        """Total withheld in company currency, as booked on the invoices."""
        self.ensure_one()
        return self.company_id.currency_id.round(sum(self.retention_line_ids.mapped('retention_amount_company')))

    def _get_report_lines(self):
        """Lines of the printed receipt, in company currency: one per invoice and rate for IVA,
        one per invoice and concept for ISLR, one per invoice for municipal."""
        self.ensure_one()
        groups = {}
        for line in self.retention_line_ids:
            invoice = line.invoice_id
            if self.type_retention == 'iva':
                key = (invoice, line.tax_id.amount)
            elif self.type_retention == 'islr':
                key = (invoice, line.islr_rate_id)
            else:
                key = (invoice,)
            group = groups.setdefault(key, {
                'invoice': invoice,
                'line': line,
                'base_amount': 0.0,
                'iva_amount': 0.0,
                'subtract_amount': 0.0,
                'retention_amount': 0.0,
            })
            for field_name in ('base_amount', 'iva_amount', 'subtract_amount', 'retention_amount'):
                group[field_name] += line[f'{field_name}_company']
        result = []
        printed_invoices = self.env['account.move']
        for group in groups.values():
            invoice, line = group['invoice'], group['line']
            sign = -1 if invoice.move_type in REFUND_TYPES else 1
            # Document totals only on the first line of each invoice
            first_line = invoice not in printed_invoices
            printed_invoices |= invoice
            exempt = self.env['account.ve.book']._get_tax_breakdown(invoice)['exempt']['base'] if first_line else 0.0
            result.append({
                **group,
                'exempt_amount': sign * exempt,
                'date': invoice.invoice_date or invoice.date,
                'document_number': invoice._get_fiscal_document_number(),
                'control_number': invoice.control_number or '',
                'transaction_type': invoice._get_fiscal_transaction_type(),
                'affected_invoice': invoice._get_affected_invoice()._get_fiscal_document_number()
                    if invoice._get_affected_invoice() else '',
                'is_credit_note': invoice.move_type in REFUND_TYPES,
                'is_debit_note': bool(invoice._get_debit_origin()),
                'invoice_total': sign * abs(invoice.amount_total_signed) if first_line else 0.0,
                'tax_rate': line.tax_id.amount,
                'retention_rate': line.retention_rate,
                'base_percent': line.base_percent,
                'concept': line.islr_rate_id.concept_id.name or line.note or '',
                'concept_code': line.islr_rate_id.code or '',
                't2_bracket': line.t2_bracket_id.display_name or '',
                't2_accumulated_base': line.t2_accumulated_base,
                't2_accumulated_ut': line.t2_accumulated_ut,
                't2_withheld_before': line.t2_withheld_before,
                'has_subtrahend': bool(line.islr_rate_id.subtract),
            })
        return result

    def action_cancel(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Cancel Withholding Receipt'),
            'res_model': 'account.retention.cancel.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_retention_id': self.id if len(self) == 1 else False,
                'active_ids': self.ids,
            },
        }



class AccountRetentionLine(models.Model):
    _name = 'account.retention.line'
    _description = 'Withholding Receipt Line'
    _order = 'sequence, id'
    _check_company_auto = True

    retention_id = fields.Many2one(
        'account.retention', string='Withholding Receipt', required=True,
        ondelete='cascade', index=True,
    )
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(
        related='retention_id.company_id', store=True, readonly=True, index=True,
    )
    currency_id = fields.Many2one(
        related='retention_id.currency_id', store=True, readonly=True,
    )
    invoice_id = fields.Many2one(
        'account.move', string='Invoice', required=True, check_company=True,
        domain="[('id', 'in', parent.invoices_ids)]",
    )
    # The taxes of the receipt type: IVA taxes on IVA receipts, taxes classified 'Not VAT' (the former
    # municipal taxes) on municipal ones, none on ISLR ones
    tax_id = fields.Many2one(
        'account.tax', string='Tax', check_company=True,
        domain=f"[('tax_group_id.l10n_ve_tax_type', 'in', {list(VAT_TYPES)!r} if parent.type_retention == 'iva' "
               "else ['other'] if parent.type_retention == 'municipal' else [])]",
    )
    base_amount = fields.Monetary(string='Base Amount', required=True, currency_field='currency_id')
    iva_amount = fields.Monetary(string='IVA Amount', currency_field='currency_id')
    islr_rate_id = fields.Many2one('account.wh.islr.rates', string='ISLR Rate')
    municipal_concept_id = fields.Many2one(
        'account.wh.municipal.rates', string='Municipal Concept', check_company=True,
        help='Municipal activity concept; its rate becomes the withholding rate.',
    )
    base_percent = fields.Float(
        string='Taxable Base (%)', digits=(16, 2), default=100.0,
        help='ISLR: percentage of the base amount subject to withholding.',
    )
    retention_rate = fields.Float(string='Withholding Rate (%)', required=True, digits=(16, 4))
    subtract_amount = fields.Monetary(
        string='Subtrahend', currency_field='currency_id',
        help='ISLR: subtrahend (sustraendo) of the rate, converted from Tax Units.',
    )
    retention_amount = fields.Monetary(
        string='Withheld Amount', compute='_compute_retention_amount', store=True,
        currency_field='currency_id', readonly=True,
    )
    # Fiscal amounts in company currency, taken from the invoice when the line is generated, so the
    # entry, books, SENIAT files and printed receipt match the invoice in bolívares whatever the
    # receipt currency. Lines edited by hand convert the receipt amounts.
    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')
    base_amount_company = fields.Monetary(
        string='Base Amount (Company Currency)', currency_field='company_currency_id',
        compute='_compute_base_amount_company', store=True, readonly=False,
    )
    iva_amount_company = fields.Monetary(
        string='IVA Amount (Company Currency)', currency_field='company_currency_id',
        compute='_compute_iva_amount_company', store=True, readonly=False,
    )
    subtract_amount_company = fields.Monetary(
        string='Subtrahend (Company Currency)', currency_field='company_currency_id',
        compute='_compute_subtract_amount_company', store=True, readonly=False,
    )
    # Not readonly so the migration can set the amounts entries were posted with
    retention_amount_company = fields.Monetary(
        string='Withheld Amount (Company Currency)', currency_field='company_currency_id',
        compute='_compute_retention_amount_company', store=True, readonly=False,
    )
    note = fields.Char(string='Description')
    # Tarifa N° 2: what the withholding was computed on, in company currency (printed on the receipt)
    t2_accumulated_base = fields.Monetary(
        string='Net Paid Before in the Year', currency_field='company_currency_id', copy=False, readonly=True,
    )
    t2_accumulated_ut = fields.Float(string='Net Paid Before in the Year (UT)', digits=(16, 2), copy=False, readonly=True)
    t2_withheld_before = fields.Monetary(
        string='Withheld Before in the Year', currency_field='company_currency_id', copy=False, readonly=True,
    )
    t2_bracket_id = fields.Many2one('account.wh.islr.bracket', string='Tarifa N° 2 Bracket', copy=False, readonly=True)
    t2_manual = fields.Boolean(
        string='Tarifa N° 2 Set by Hand', copy=False,
        help='The rate or the subtrahend of this Tarifa N° 2 line were changed by hand: the emission keeps them.',
    )

    @api.model
    def _get_withheld_amount_for(self, type_retention, retention_rate, base_percent, base_amount, iva_amount, subtract_amount):
        """Withheld by a line with those figures: the IVA at the rate, the taxable share of the base at the rate
        minus the subtrahend (ISLR), the base at the rate (municipal). Never negative. The estimate of an invoice
        without its receipt (account.move._get_retention_estimate) uses it too."""
        if type_retention == 'iva':
            amount = iva_amount * retention_rate / 100.0
        elif type_retention == 'islr':
            taxable_amount = base_amount * base_percent / 100.0
            amount = taxable_amount * retention_rate / 100.0 - subtract_amount
        else:
            amount = base_amount * retention_rate / 100.0
        return max(amount, 0.0)

    def _get_withheld_amount(self, base_amount, iva_amount, subtract_amount):
        self.ensure_one()
        return self._get_withheld_amount_for(
            self.retention_id.type_retention, self.retention_rate, self.base_percent,
            base_amount, iva_amount, subtract_amount,
        )

    @api.depends(
        'retention_id.type_retention', 'base_amount', 'iva_amount', 'base_percent',
        'retention_rate', 'subtract_amount',
    )
    def _compute_retention_amount(self):
        for line in self:
            line.retention_amount = line._get_withheld_amount(line.base_amount, line.iva_amount, line.subtract_amount)

    # One compute per amount: editing one of them by hand leaves the others as taken from the invoice
    @api.depends('base_amount')
    def _compute_base_amount_company(self):
        for line in self:
            line.base_amount_company = line._to_company_currency(line.base_amount)

    @api.depends('iva_amount')
    def _compute_iva_amount_company(self):
        for line in self:
            line.iva_amount_company = line._to_company_currency(line.iva_amount)

    @api.depends('subtract_amount')
    def _compute_subtract_amount_company(self):
        for line in self:
            line.subtract_amount_company = line._to_company_currency(line.subtract_amount)

    @api.depends(
        'retention_id.type_retention', 'base_amount_company', 'iva_amount_company', 'base_percent',
        'retention_rate', 'subtract_amount_company',
    )
    def _compute_retention_amount_company(self):
        for line in self:
            line.retention_amount_company = line._get_withheld_amount(
                line.base_amount_company, line.iva_amount_company, line.subtract_amount_company,
            )

    def write(self, vals):
        # Migrations fill new columns of emitted receipts with retention_unlock
        if not self.env.context.get('retention_unlock') and self.retention_id.filtered(lambda r: r.state != 'draft'):
            raise UserError(_('The lines of emitted or cancelled withholding receipts cannot be changed.'))
        result = super().write(vals)
        # A Tarifa N° 2 line changed by hand keeps its values at the emission
        if not self.env.context.get('tarifa_2_compute') and {'retention_rate', 'subtract_amount', 'subtract_amount_company'} & set(vals):
            self.filtered(lambda line: line.islr_rate_id.tariff == 'tarifa_2' and not line.t2_manual) \
                .with_context(tarifa_2_compute=True).write({'t2_manual': True})
        return result

    def _get_tarifa_2_fiscal_year_start(self):
        """First day of the fiscal year of the beneficiary containing the receipt date (Reglamento de la Ley de
        ISLR, art. 148): the calendar year unless its contact states another starting month."""
        self.ensure_one()
        date = self.retention_id.date_emision
        month = int(self.retention_id.partner_id.islr_fiscalyear_start_month or 1)
        return date.replace(year=date.year if date.month >= month else date.year - 1, month=month, day=1)

    def _get_tarifa_2_history(self):
        """(net enrichment, withheld, date) of what was paid to the beneficiary before this line in its fiscal
        year: the Tarifa N° 2 lines of emitted receipts and the earlier ones of this receipt, and the credit
        notes of Tarifa N° 2 concepts, which lower the accumulated net without giving back any withholding
        (what was withheld in excess is the beneficiary's to deduct, Decreto 1.808, art. 11)."""
        self.ensure_one()
        retention = self.retention_id
        partner = retention.partner_id
        date_from = self._get_tarifa_2_fiscal_year_start()
        root = retention.company_id.root_id
        concept = self.islr_rate_id.concept_id
        domain = [
            ('company_id', 'child_of', root.id),
            ('retention_id', '!=', retention.id),
            ('retention_id.state', '=', 'emitted'),
            ('retention_id.partner_id', '=', partner.id),
            ('retention_id.retention_scope', '=', retention.retention_scope),
            ('retention_id.date_emision', '>=', date_from),
            ('retention_id.date_emision', '<=', retention.date_emision),
            ('islr_rate_id.tariff', '=', 'tarifa_2'),
        ]
        if TARIFA_2_BY_CONCEPT:
            domain.append(('islr_rate_id.concept_id', '=', concept.id))
        earlier = retention.retention_line_ids.filtered(
            lambda line: line.islr_rate_id.tariff == 'tarifa_2'
            and (line.sequence, line.id) < (self.sequence, self.id)
            and (not TARIFA_2_BY_CONCEPT or line.islr_rate_id.concept_id == concept)
        )
        history = [
            (line.base_amount_company * line.base_percent / 100, line.retention_amount_company, line.retention_id.date_emision)
            for line in self.sudo().search(domain) | earlier
        ]
        refund_lines = self.env['account.move.line'].sudo().search([
            ('company_id', 'child_of', root.id),
            ('move_id.move_type', '=', 'out_refund' if retention.retention_scope == 'customer' else 'in_refund'),
            ('move_id.state', '=', 'posted'),
            ('move_id.commercial_partner_id', '=', partner.id),
            ('move_id.invoice_date', '>=', date_from),
            ('move_id.invoice_date', '<=', retention.date_emision),
            ('display_type', '=', 'product'),
            ('islr_concept_id', '!=', False),
        ])
        for refund_line in refund_lines:
            refund = refund_line.move_id
            rate = refund_line.islr_concept_id._get_rate(refund._get_withheld_partner().islr_person_type, refund.invoice_date)
            if rate.tariff == 'tarifa_2' and (not TARIFA_2_BY_CONCEPT or rate.concept_id == concept):
                history.append((-abs(refund_line.balance) * rate.base / 100, 0.0, refund.invoice_date))
        return history

    def _compute_tarifa_2(self):
        """Tarifa N° 2 lines get the bracket of the net enrichment paid to the beneficiary in its fiscal year,
        this line included, and a subtrahend such that the usual formula (base × %base × rate − subtrahend)
        withholds the tax of that total minus what was already withheld. Amounts are accumulated in Tax Units,
        each at the UT of its date, so a new UT value does not change what was paid before."""
        Bracket = self.env['account.wh.islr.bracket']
        tax_units = {}

        def tax_unit(date):
            if date not in tax_units:
                tax_units[date] = self.env['account.wh.ut']._get_value(date)
            return tax_units[date]

        lines = self.filtered(lambda line: line.islr_rate_id.tariff == 'tarifa_2' and not line.t2_manual)
        for line in lines.sorted(lambda line: (line.retention_id.id, line.sequence, line.id)):
            history = line._get_tarifa_2_history()
            net_before_ut = sum(net / tax_unit(date) for net, _withheld, date in history)
            withheld_before_ut = sum(withheld / tax_unit(date) for _net, withheld, date in history)
            today_unit = tax_unit(line.retention_id.date_emision)
            net = line.base_amount_company * line.base_percent / 100
            bracket = Bracket._get_bracket('tarifa_2', net_before_ut + net / today_unit)
            rate = bracket.rate / 100
            # (rate × total − bracket subtrahend − withheld before) UT × today's UT = rate × net − subtrahend
            subtract_company = line.company_currency_id.round(
                (bracket.subtract_ut + withheld_before_ut - rate * net_before_ut) * today_unit
            )
            invoice = line.invoice_id
            line.with_context(tarifa_2_compute=True).write({
                'retention_rate': bracket.rate,
                'subtract_amount_company': subtract_company,
                'subtract_amount': invoice._convert_to_retention_currency(
                    subtract_company / invoice._get_company_currency_rate(), subtract_company, line.currency_id,
                ),
                't2_accumulated_base': sum(net for net, _withheld, _date in history),
                't2_accumulated_ut': net_before_ut,
                't2_withheld_before': sum(withheld for _net, withheld, _date in history),
                't2_bracket_id': bracket.id,
            })

    @api.ondelete(at_uninstall=False)
    def _unlink_except_emitted(self):
        if self.retention_id.filtered(lambda retention: retention.state != 'draft'):
            raise UserError(_('The lines of emitted or cancelled withholding receipts cannot be deleted.'))

    @api.onchange('municipal_concept_id')
    def _onchange_municipal_concept_id(self):
        if self.municipal_concept_id:
            self.retention_rate = self.municipal_concept_id.rate
            self.note = self.municipal_concept_id.display_name

    def _to_company_currency(self, amount):
        """Converts an amount of the receipt to company currency: at the rate the invoice was
        booked with (BCV rate of the invoice) when the receipt is in the invoice currency, at the
        rate of the invoice date otherwise, as account.move._convert_to_retention_currency."""
        self.ensure_one()
        invoice = self.invoice_id
        if self.currency_id == invoice.company_currency_id:
            return amount
        if self.currency_id == invoice.currency_id:
            return amount * invoice._get_company_currency_rate()
        return self.currency_id._convert(
            amount, invoice.company_currency_id, invoice.company_id, invoice.invoice_date or invoice.date, round=False,
        )

    def _get_withheld_invoice_currency(self):
        """Withheld amount in the invoice currency, at the rate the invoice was booked with: what
        the withholding entry takes off the invoice."""
        self.ensure_one()
        return self.retention_amount_company / self.invoice_id._get_company_currency_rate()

    @api.constrains('invoice_id', 'retention_id')
    def _check_invoice_is_selected(self):
        for line in self:
            if line.invoice_id and line.invoice_id not in line.retention_id.invoices_ids:
                raise ValidationError(_('The line invoice must be included in the receipt invoices.'))
