from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


RATE_PERSON_TYPES = [
    ('PNRE', 'PNRE - Persona Natural Residente'),
    ('PNNR', 'PNNR - Persona Natural No Residente'),
    ('PJDO', 'PJDO - Persona Jurídica Domiciliada'),
    ('PJND', 'PJND - Persona Jurídica No Domiciliada'),
]

# res.partner.islr_person_type -> account.wh.islr.rates.name
# A non domiciled company with a permanent establishment withholds as a domiciled one.
PERSON_TYPE_RATE = {
    'pnre': 'PNRE',
    'pnnr': 'PNNR',
    'pjdo': 'PJDO',
    'pjnd': 'PJND',
    'ppjnd': 'PJDO',
}


class AccountWhIslrConcept(models.Model):
    _name = 'account.wh.islr.concept'
    _description = 'ISLR Withholding Concept'
    _order = 'name, id'

    name = fields.Char(string='Concept', required=True)
    withholdable = fields.Boolean(
        string='Withholdable', default=True,
        help='Uncheck it for concepts that are not subject to ISLR withholding.',
    )
    active = fields.Boolean(default=True)
    rate_ids = fields.One2many('account.wh.islr.rates', 'concept_id', string='Rates')

    def _get_rate(self, person_type, date=None):
        """Rate of this concept for a partner ISLR person type (res.partner.islr_person_type),
        in force on the date (rates without validity dates are always in force)."""
        self.ensure_one()
        rate_name = PERSON_TYPE_RATE.get(person_type)
        return self.rate_ids.filtered(
            lambda rate: rate.name == rate_name and rate._is_valid_on(date)
        ).sorted(lambda rate: rate.date_from or fields.Date.to_date('1900-01-01'), reverse=True)[:1]


class AccountWhIslrRates(models.Model):
    _name = 'account.wh.islr.rates'
    _description = 'ISLR Withholding Rate'
    _order = 'concept_id, code, id'

    name = fields.Selection(RATE_PERSON_TYPES, string='Person Type', required=True)
    code = fields.Char(string='SENIAT Code', required=True)
    concept_id = fields.Many2one(
        'account.wh.islr.concept', string='Concept', required=True, ondelete='cascade', index=True,
    )
    nature = fields.Boolean(string='Natural Person')
    residence = fields.Boolean(string='Resident / Domiciled')
    minimum = fields.Float(
        string='Minimum (UT)', digits=(16, 4),
        help='Withholding applies only when the taxable base exceeds this amount of Tax Units.',
    )
    base = fields.Float(
        string='Taxable Base (%)', digits=(16, 2), default=100.0,
        help='Percentage of the amount that is subject to withholding.',
    )
    wh_perc = fields.Float(string='Withholding Rate (%)', digits=(16, 2))
    subtract = fields.Float(
        string='Subtrahend (UT)', digits=(16, 4),
        help='Amount of Tax Units subtracted from the withholding (sustraendo).',
    )
    # Decreto 1.808, art. 9, parágrafo primero: non domiciled legal persons are withheld on the net amounts
    # paid to them in the fiscal year, with the progressive Tarifa N° 2, minus what was already withheld
    tariff = fields.Selection(
        [('fixed', 'Fixed Rate'), ('tarifa_2', 'Tarifa N° 2 (accumulated)')],
        string='Tariff', required=True, default='fixed',
        help='Tarifa N° 2: 15 % up to 2,000 UT, 22 % minus 140 UT up to 3,000 UT, 34 % minus 500 UT above, '
             'on the net amounts paid to the beneficiary in the fiscal year, minus what was already withheld.',
    )

    # Art. 9, numeral 14: card issuers withhold on the amount paid divided by (1 + IVA rate / 100)
    base_rule = fields.Selection(
        [('untaxed', 'Untaxed Amount'), ('total_without_iva', 'Amount Paid / (1 + IVA)')],
        string='Base Rule', required=True, default='untaxed',
        help='Untaxed Amount: the untaxed amount of the invoice lines. Amount Paid / (1 + IVA): the total of the '
             'lines divided by 1 plus the general IVA rate (payments of credit and debit card issuers).',
    )
    # Validity: a reform of the rates keeps the old ones for the invoices dated before it
    date_from = fields.Date(string='Valid From')
    date_to = fields.Date(string='Valid To')

    @api.depends('code', 'name', 'wh_perc', 'tariff')
    def _compute_display_name(self):
        for rate in self:
            rate.display_name = f'[{rate.code}] {rate.name} ' + ('T2' if rate.tariff == 'tarifa_2' else f'{rate.wh_perc:g}%')

    def _is_valid_on(self, date):
        self.ensure_one()
        return not date or ((not self.date_from or self.date_from <= date) and (not self.date_to or date <= self.date_to))

    @api.constrains('concept_id', 'name', 'date_from', 'date_to')
    def _check_validity_overlap(self):
        for rate in self:
            if rate.date_from and rate.date_to and rate.date_from > rate.date_to:
                raise ValidationError(_('The validity of the ISLR rate %s ends before it starts.', rate.display_name))
            same = rate.concept_id.rate_ids.filtered(lambda other: other != rate and other.name == rate.name)
            for other in same:
                starts_before_other_ends = not other.date_to or not rate.date_from or rate.date_from <= other.date_to
                ends_after_other_starts = not rate.date_to or not other.date_from or other.date_from <= rate.date_to
                if starts_before_other_ends and ends_after_other_starts:
                    raise ValidationError(_(
                        'The ISLR rates %(rate)s and %(other)s of the same concept and person type are valid on the same dates.',
                        rate=rate.display_name, other=other.display_name,
                    ))


class AccountWhIslrBracket(models.Model):
    """Brackets of the progressive tariffs (Decreto 1.808, art. 9, parágrafo primero: Tarifa N° 2)."""
    _name = 'account.wh.islr.bracket'
    _description = 'ISLR Tariff Bracket'
    _order = 'tariff, sequence, id'

    tariff = fields.Selection([('tarifa_2', 'Tarifa N° 2')], string='Tariff', required=True, default='tarifa_2')
    sequence = fields.Integer(default=10)
    up_to_ut = fields.Float(string='Up To (UT)', digits=(16, 2), help='0: no upper limit.')
    rate = fields.Float(string='Rate (%)', digits=(16, 2), required=True)
    subtract_ut = fields.Float(string='Subtrahend (UT)', digits=(16, 2))

    @api.depends('rate', 'subtract_ut', 'up_to_ut')
    def _compute_display_name(self):
        for bracket in self:
            subtract = f' - {bracket.subtract_ut:g} UT' if bracket.subtract_ut else ''
            limit = f' (≤ {bracket.up_to_ut:,.0f} UT)' if bracket.up_to_ut else ''
            bracket.display_name = f'{bracket.rate:g} %{subtract}{limit}'

    @api.model
    def _get_bracket(self, tariff, amount_ut):
        """Bracket of an amount in Tax Units: the first whose limit is not exceeded."""
        brackets = self.search([('tariff', '=', tariff)])
        if not brackets:
            raise UserError(_('The brackets of %s are not configured (Venezuelan withholdings configuration).', tariff))
        return next((bracket for bracket in brackets if not bracket.up_to_ut or amount_ut <= bracket.up_to_ut), brackets[-1])


class AccountWhUt(models.Model):
    _name = 'account.wh.ut'
    _description = 'Tax Unit (Unidad Tributaria)'
    _order = 'date desc, id desc'
    _rec_name = 'date'

    date = fields.Date(string='Valid From', required=True)
    amount = fields.Float(string='Value (Bs)', required=True, digits=(16, 2))
    name = fields.Char(string='Legal Reference', help='Gaceta Oficial and Providencia that set the value.')

    _account_wh_ut_date_uniq = models.Constraint(
        'unique(date)',
        'There is already a Tax Unit value for this date.',
    )

    @api.model
    def _get_value(self, date):
        """Tax Unit value in force on the given date."""
        tax_unit = self.search([('date', '<=', date)], limit=1)
        if not tax_unit:
            raise UserError(_(
                'No hay un valor de Unidad Tributaria vigente al %s. Regístrelo en '
                'Facturación > Configuración > Retenciones Venezuela > Unidad Tributaria.',
                date,
            ))
        return tax_unit.amount
