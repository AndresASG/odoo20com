from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

CONTROL_NUMBER_SEQUENCE_CODE = 'l10n_ve_dmp.control_number'


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    # Customer documents posted without a control number get the next one (account.move._assign_control_number)
    control_number_auto = fields.Boolean(
        string='Automatic Control Number',
        help='Customer invoices, credit notes and debit notes of this journal posted without a control number '
             'get the next number of the control number sequence. A number typed in the document is kept.',
    )
    # Not check_company: branches number with the sequence of their root company (account.move control
    # numbers are unique by RIF), _check_control_number_sequence_company checks it
    control_number_sequence_id = fields.Many2one(
        'ir.sequence', string='Control Number Sequence', copy=False,
        help='One per taxpayer, shared by the journals of the company and its branches with the automatic control '
             'number. A branch with its own series of forms can have another sequence, with its own prefix.',
    )
    control_number_next = fields.Integer(
        string='Next Control Number', compute='_compute_control_number_next', inverse='_inverse_control_number_next',
    )

    @api.depends('control_number_sequence_id.number_next_actual')
    def _compute_control_number_next(self):
        for journal in self:
            journal.control_number_next = journal.control_number_sequence_id.number_next_actual

    def _inverse_control_number_next(self):
        # Only administrators write sequences
        for journal in self.filtered('control_number_sequence_id'):
            journal.control_number_sequence_id.sudo().number_next_actual = journal.control_number_next

    @api.constrains('control_number_sequence_id', 'company_id')
    def _check_control_number_sequence_company(self):
        for journal in self.filtered('control_number_sequence_id'):
            sequence_company = journal.control_number_sequence_id.sudo().company_id
            if sequence_company and sequence_company not in journal.company_id.parent_ids:
                raise ValidationError(_(
                    'The control number sequence of the journal %(journal)s belongs to %(company)s.',
                    journal=journal.display_name, company=sequence_company.display_name,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        journals = super().create(vals_list)
        for journal, vals in zip(journals, vals_list):
            journal._ensure_control_number_sequence(vals.get('control_number_next'))
        return journals

    def write(self, vals):
        result = super().write(vals)
        if {'control_number_auto', 'control_number_sequence_id'} & set(vals):
            for journal in self:
                journal._ensure_control_number_sequence(vals.get('control_number_next'))
        return result

    def _ensure_control_number_sequence(self, number_next=None):
        """A journal with the automatic control number and no sequence gets the one of its root company, created
        the first time: no gaps, "00-" and 8 digits as the pre-printed forms. A next number written with the
        option, before the sequence existed, is set on it."""
        self.ensure_one()
        if not self.control_number_auto or self.control_number_sequence_id:
            return
        root = self.company_id.root_id
        Sequence = self.env['ir.sequence'].sudo()
        sequence = Sequence.search([('code', '=', CONTROL_NUMBER_SEQUENCE_CODE), ('company_id', '=', root.id)], limit=1)
        if not sequence:
            sequence = Sequence.create({
                'name': _('Control numbers - %s', root.name),
                'code': CONTROL_NUMBER_SEQUENCE_CODE,
                'implementation': 'no_gap',
                'prefix': '00-',
                'padding': 8,
                'company_id': root.id,
            })
        self.control_number_sequence_id = sequence
        if number_next:
            sequence.number_next_actual = number_next
