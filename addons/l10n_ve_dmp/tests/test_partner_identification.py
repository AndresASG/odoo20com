from odoo.exceptions import ValidationError
from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.l10n_ve_dmp.tools.partner_identifiers import PASSPORT, VE_CI


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestPartnerIdentification(AccountTestInvoicingCommon):
    """The RIF in the tax id (core VE_RIF, check_vat_ve) and the identity card in the identifier VE_CI, in a
    company with the Venezuelan package (the unique number check only applies there)."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.venezuela = cls.env.ref('base.ve')
        cls.colombia = cls.env.ref('base.co')

    def _partner(self, **values):
        return self.env['res.partner'].create({'name': 'Contacto VE', 'country_id': self.venezuela.id, **values})

    def test_identifiers_offered_in_venezuela(self):
        partner = self._partner()
        self.assertIn(VE_CI, partner.available_additional_identifiers_metadata)
        self.assertIn(PASSPORT, partner.available_additional_identifiers_metadata)

    def test_rif_checked_natively(self):
        partner = self._partner(vat='J-12345678-4')
        self.assertEqual(partner.vat, 'J123456784')
        self.assertEqual(partner._get_rif(), 'J123456784')
        self.assertTrue(partner.is_company)
        dotted = self._partner(vat='V-12.345.678-1')
        self.assertEqual(dotted.vat, 'V123456781')
        self.assertFalse(dotted.is_company, "A V RIF is a natural person")

    def test_tax_id_not_validated(self):
        """The tax id of a Venezuelan partner is stored as typed: the check digit is not required."""
        wrong_check_digit = self._partner(vat='j-31282065-8')
        self.assertEqual(wrong_check_digit.vat, 'J312820658')
        self.assertTrue(wrong_check_digit.is_company)
        without_check_digit = self._partner(name='Sin digito', vat='J-12.345.678')
        self.assertEqual(without_check_digit.vat, 'J12345678')
        passport = self._partner(name='Pasaporte', vat='ab 123456')
        self.assertEqual(passport.vat, 'AB123456')
        no_country = self.env['res.partner'].create({'name': 'Sin pais', 'vat': 'J987654320'})
        self.assertEqual(no_country.vat, 'J987654320')

    def test_rif_checked_whatever_the_country(self):
        foreign = self.env['res.partner'].create({
            'name': 'Domiciliada fuera', 'country_id': self.colombia.id, 'vat': 'J-98765432-4',
        })
        self.assertEqual(foreign.vat, 'J987654324')
        self.assertTrue(foreign.is_company)

    def test_identity_card(self):
        partner = self._partner(additional_identifiers={VE_CI: '12.345.679'})
        self.assertEqual(partner._get_additional_identifier(VE_CI), 'V12345679')
        self.assertEqual(partner._get_rif(), 'V12345679')
        self.assertFalse(partner.is_company)
        partner.additional_identifiers = {VE_CI: 'e-81234567'}
        self.assertEqual(partner._get_rif(), 'E81234567')
        with self.assertRaises(ValidationError):
            partner.additional_identifiers = {VE_CI: 'V123456781'}
        with self.assertRaises(ValidationError):
            partner.additional_identifiers = {VE_CI: 'V12'}

    def test_identity_card_typed_in_tax_id(self):
        """Partners created with the identity card in the tax id (point of sale, portal, imports)."""
        person = self._partner(vat='V23456789')
        self.assertFalse(person.vat)
        self.assertEqual(person._get_additional_identifier(VE_CI), 'V23456789')
        self.assertEqual(person._get_rif(), 'V23456789')
        company = self._partner(vat='J312820659')
        self.assertEqual(company.vat, 'J312820659')
        self.assertFalse(company._get_additional_identifier(VE_CI))

    def test_person_form_with_identity_card(self):
        with Form(self.env['res.partner']) as form:
            form.name = 'Persona natural'
            form.country_id = self.venezuela
            form.vat = '21345678'
            self.assertFalse(form.vat)
        partner = form.record
        self.assertFalse(partner.vat)
        self.assertEqual(partner._get_additional_identifier(VE_CI), 'V21345678')
        self.assertFalse(partner.is_company)

    def test_contacts_share_the_rif(self):
        company = self._partner(name='Empresa con contactos', vat='G200000031')
        contact = self.env['res.partner'].create({'name': 'Persona de contacto', 'parent_id': company.id})
        self.assertEqual(contact.vat, company.vat)
        invoice_address = self.env['res.partner'].create({
            'name': 'Direccion de facturacion', 'parent_id': company.id, 'type': 'invoice',
        })
        self.assertEqual(invoice_address.vat, company.vat)
        self.assertEqual(invoice_address._get_rif(), 'G200000031')
        with self.assertRaises(ValidationError):
            self._partner(name='Otra empresa', vat='G200000031')

    def test_contacts_of_a_person_print_its_identity_card(self):
        person = self._partner(name='Persona', additional_identifiers={VE_CI: 'V12345678'})
        address = self.env['res.partner'].create({'name': 'Direccion', 'parent_id': person.id, 'type': 'invoice'})
        self.assertEqual(address._get_rif(), 'V12345678')

    def test_identity_card_unique(self):
        self._partner(name='Persona 1', additional_identifiers={VE_CI: 'V12345678'})
        with self.assertRaises(ValidationError):
            self._partner(name='Persona 2', additional_identifiers={VE_CI: 'V12.345.678'})

    def test_no_vat_can_repeat(self):
        first = self._partner(name='Sin RIF 1', vat='/')
        second = self._partner(name='Sin RIF 2', vat='/')
        self.assertEqual((first | second).mapped('vat'), ['/', '/'])

    def test_no_vat(self):
        partner = self._partner(vat='/')
        self.assertEqual(partner._get_rif(), '')
