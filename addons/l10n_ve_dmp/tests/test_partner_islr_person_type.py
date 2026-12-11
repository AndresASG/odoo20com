from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestPartnerIslrPersonType(AccountTestInvoicingCommon):
    """The Condición ISLR of a contact is one field (islr_person_type) that the user chooses in the form, and the
    ISLR withholdings use the rate of the condition chosen."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.company.write({'retention_auto_iva': False, 'retention_auto_islr': False})
        cls.company.partner_id.write({'wh_iva_agent': True, 'wh_iva_rate': '75', 'islr_withholding_agent': True})
        cls.venezuela = cls.env.ref('base.ve')
        cls.Partner = cls.env['res.partner'].with_company(cls.company)
        cls.env['account.wh.ut'].create({'date': '2000-01-01', 'amount': 10.0})
        # A different rate for each condition, without minimum nor subtrahend
        cls.rates = {'PNRE': 1.0, 'PNNR': 2.0, 'PJDO': 3.0, 'PJND': 5.0}
        cls.concept = cls.env['account.wh.islr.concept'].create({
            'name': 'Servicios de prueba',
            'rate_ids': [Command.create({'name': name, 'code': f'T{name}', 'wh_perc': rate}) for name, rate in cls.rates.items()],
        })
        cls.purchase_tax = cls.env['account.chart.template'].with_company(cls.company).ref('tax3purchase')

    def _rif(self, letter, digits):
        """A RIF with its check digit (res.partner.check_vat_ve)."""
        return next(
            rif for rif in (f'{letter}{digits}{check}' for check in range(10)) if self.env['res.partner'].check_vat_ve(rif)
        )

    def _vendor(self, vat, **values):
        return self.Partner.create({'name': f'Proveedor {vat}', 'vat': vat, 'country_id': self.venezuela.id, **values})

    def _bill(self, partner, price_unit=1000.0):
        return self._create_invoice(
            move_type='in_invoice', partner_id=partner.id, post=True, currency_id=self.company.currency_id.id,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': price_unit,
                'tax_ids': [Command.set(self.purchase_tax.ids)], 'islr_concept_id': self.concept.id,
            })],
        )

    # ------------------------------------------------------------------
    # The field
    # ------------------------------------------------------------------

    def test_the_two_old_fields_are_gone(self):
        fields = self.env['res.partner']._fields
        self.assertNotIn('people_type_individual', fields)
        self.assertNotIn('people_type_company', fields)
        field = fields['islr_person_type']
        self.assertTrue(field.store)
        self.assertFalse(field.readonly)
        self.assertEqual([key for key, _label in field.selection], ['pnre', 'pnnr', 'pjdo', 'pjnd'])

    def test_a_new_contact_is_proposed_the_usual_condition(self):
        self.assertEqual(self._vendor('J123456784').islr_person_type, 'pjdo')
        self.assertEqual(self._vendor('V123456781').islr_person_type, 'pnre')

    def test_the_user_chooses_the_condition(self):
        company = self._vendor('J123456784', islr_person_type='pjnd')
        self.assertEqual(company.islr_person_type, 'pjnd')
        person = self._vendor('V123456781')
        person.islr_person_type = 'pnnr'
        self.assertEqual(person.islr_person_type, 'pnnr')

    def test_a_condition_that_does_not_fit_is_refused(self):
        with self.assertRaises(ValidationError):
            self._vendor('J123456784', islr_person_type='pnre')
        person = self._vendor('V123456781')
        with self.assertRaises(ValidationError):
            person.islr_person_type = 'pjdo'

    def test_changing_kind_of_contact_keeps_the_residence(self):
        partner = self._vendor('J123456784', islr_person_type='pjnd')
        partner.vat = 'V123456781'
        self.assertFalse(partner.is_company)
        self.assertEqual(partner.islr_person_type, 'pnnr')
        partner.vat = 'J123456784'
        self.assertEqual(partner.islr_person_type, 'pjnd')

    def test_condition_is_chosen_in_the_form(self):
        state = self.env['res.country.state'].search([('country_id', '=', self.venezuela.id)], limit=1)
        with Form(self.Partner) as form:
            form.name = 'Proveedor del formulario'
            form.country_id = self.venezuela
            form.state_id = state
            form.vat = 'J123456784'
            self.assertEqual(form.islr_person_type, 'pjdo')
            form.islr_person_type = 'pjnd'
        self.assertEqual(form.record.islr_person_type, 'pjnd')

        with Form(self.Partner) as form:
            form.name = 'Persona Natural del formulario'
            form.country_id = self.venezuela
            form.vat = 'V123456781'
            self.assertEqual(form.islr_person_type, 'pnre')
            form.islr_person_type = 'pnnr'
        self.assertEqual(form.record.islr_person_type, 'pnnr')

    # ------------------------------------------------------------------
    # Withholdings
    # ------------------------------------------------------------------

    def test_islr_withholding_uses_the_condition_chosen(self):
        for vat, person_type, rate_name in (
            (self._rif('J', '11111111'), 'pjdo', 'PJDO'),
            (self._rif('J', '22222222'), 'pjnd', 'PJND'),
            (self._rif('V', '11111111'), 'pnre', 'PNRE'),
            (self._rif('V', '22222222'), 'pnnr', 'PNNR'),
        ):
            with self.subTest(person_type=person_type):
                vendor = self._vendor(vat, islr_person_type=person_type)
                bill = self._bill(vendor)
                # 1000 of base at the rate of the condition
                expected = 1000.0 * self.rates[rate_name] / 100
                self.assertAlmostEqual(bill.islr_retention_estimate, expected)
                receipt = bill._create_retentions('islr')
                receipt.action_emit()
                self.assertEqual(receipt.state, 'emitted')
                self.assertAlmostEqual(bill.islr_retention_amount, expected)
                self.assertAlmostEqual(bill.amount_residual, bill.amount_total - expected - bill.iva_retention_amount)

    def test_changing_the_condition_changes_the_next_withholding(self):
        vendor = self._vendor('J123456784')
        self.assertAlmostEqual(self._bill(vendor).islr_retention_estimate, 30.0)
        vendor.islr_person_type = 'pjnd'
        self.assertAlmostEqual(self._bill(vendor).islr_retention_estimate, 50.0)

    def test_iva_withholding_is_not_affected(self):
        vendor = self._vendor('J123456784', islr_person_type='pjnd')
        bill = self._bill(vendor)
        receipt = bill._create_retentions('iva')
        receipt.action_emit()
        # 160 of IVA withheld at 75 %
        self.assertAlmostEqual(bill.iva_retention_amount, 120.0)
