from odoo import api, fields, models


class AccountWhIslrEmployee(models.Model):
    """ISLR withheld from the salaries of employees (concept 001). Payroll is outside this module:
    the amounts are entered or imported here (standard import of the list) and the monthly ISLR XML
    of the SENIAT reports them with the withholdings of the vendors."""
    _name = 'account.wh.islr.employee'
    _description = 'Employee ISLR Withholding'
    _order = 'date desc, name, id'
    _check_company_auto = True

    company_id = fields.Many2one(
        'res.company', string='Company', required=True, index=True, default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(
        string='Payment Date', required=True, index=True, default=fields.Date.context_today,
        help='Date of the payment or credit in account of the salary: the ISLR XML of its month reports it.',
    )
    name = fields.Char(string='Employee', required=True)
    rif = fields.Char(string='RIF', required=True, help='RIF of the employee, with its letter (V012345678).')
    concept_code = fields.Char(
        string='SENIAT Code', required=True, default='001',
        help='Code of the concept in the SENIAT table: 001 for salaries and other remunerations.',
    )
    amount = fields.Monetary(string='Amount Paid', required=True, help='Salary paid or credited in the period.')
    rate = fields.Float(
        string='Withholding Rate (%)', digits=(16, 2),
        help="Percentage of the employee's ISLR form (AR-I); 0 when nothing is withheld.",
    )
    withheld_amount = fields.Monetary(string='Withheld', compute='_compute_withheld_amount', store=True)

    @api.depends('amount', 'rate')
    def _compute_withheld_amount(self):
        for line in self:
            line.withheld_amount = line.currency_id.round(line.amount * line.rate / 100) if line.currency_id else 0.0
