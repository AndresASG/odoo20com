from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.l10n_ve_dmp.hooks import UNCLASSIFIED, _classify_tax_groups


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestTaxGroupType(AccountTestInvoicingCommon):
    """IVA classification by tax group (account.tax.group.l10n_ve_tax_type)."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.chart = cls.env['account.chart.template'].with_company(cls.company_data['company'])
        cls.book = cls.env['account.ve.book']

    def _group(self, name, tax_type=False):
        return self.env['account.tax.group'].create({'name': name, 'l10n_ve_tax_type': tax_type})

    def _tax(self, name, amount, group=None, **values):
        values = {'name': name, 'amount': amount, 'amount_type': 'percent', 'type_tax_use': 'sale', **values}
        if group:
            values['tax_group_id'] = group.id
        return self.env['account.tax'].create(values)

    def test_chart_groups_are_classified(self):
        expected = {
            'tax_group_iva_0': 'exempt',
            'tax_group_iva_8': 'reduced',
            'tax_group_iva_16': 'general',
            'tax_group_iva_31': 'additional',
            'tax_group_iva_gra': 'sdcf',
        }
        for xmlid, tax_type in expected.items():
            self.assertEqual(self.chart.ref(xmlid).l10n_ve_tax_type, tax_type, xmlid)
        self.assertEqual(self.chart.ref('tax3sale').l10n_ve_tax_type, 'general')

    def test_iva_class(self):
        expected = {
            'tax0sale': 'exempt',
            'tax1sale': 'additional',
            'tax2sale': 'reduced',
            'tax3sale': 'general',
            'tax4sale': 'sdcf',
        }
        for xmlid, iva_class in expected.items():
            self.assertEqual(self.chart.ref(xmlid)._l10n_ve_get_iva_class(), iva_class, xmlid)
        # The group decides: a rated tax of an exempt group is exempt, a tax without rate is exempt in any group
        rated_exempt = self._tax('IVA 16 exento', 16.0, self.chart.ref('tax_group_iva_0'))
        self.assertEqual(rated_exempt._l10n_ve_get_iva_class(), 'exempt')
        zero_general = self._tax('IVA 0 general', 0.0, self.chart.ref('tax_group_iva_16'))
        self.assertEqual(zero_general._l10n_ve_get_iva_class(), 'exempt')
        # Without classification, the rate against the general rate decides
        unclassified = self._group('Sin clasificar')
        self.assertEqual(self._tax('IVA 9', 9.0, unclassified)._l10n_ve_get_iva_class(), 'reduced')
        self.assertEqual(self._tax('IVA 16 b', 16.0, unclassified)._l10n_ve_get_iva_class(), 'general')
        self.assertEqual(self._tax('IVA 20', 20.0, unclassified)._l10n_ve_get_iva_class(), 'additional')
        # Not IVA
        self.assertFalse(self._tax('Municipal 2', 2.0, self._group('Municipal', 'other'))._l10n_ve_get_iva_class())
        # The books count SDCF in the exempt class
        self.assertEqual(self.book._get_tax_class(self.chart.ref('tax4sale')), 'exempt')
        self.assertEqual(self.book._get_tax_class(self.chart.ref('tax1sale')), 'additional')

    def test_iva_taxes(self):
        iva = self.chart.ref('tax3sale')
        municipal = self._tax('Municipal 2', 2.0, self._group('Municipal', 'other'))
        unclassified_group = self._group('Sin clasificar')
        unclassified = self._tax('IVA 16 b', 16.0, unclassified_group)
        unclassified_zero = self._tax('Exento b', 0.0, unclassified_group)
        self.assertEqual(self.book._get_iva_taxes(iva | municipal), iva)
        self.assertFalse(self.book._get_iva_taxes(municipal))
        self.assertEqual(self.book._get_iva_taxes(unclassified), unclassified)
        self.assertEqual(self.book._get_iva_taxes(unclassified | iva), iva)
        # The IVA withholding also needs a rate on taxes without classification
        move = self.env['account.move'].new({'currency_id': self.company_data['currency'].id})
        self.assertEqual(move._get_iva_taxes(unclassified | unclassified_zero), unclassified)
        self.assertEqual(move._get_iva_taxes(self.chart.ref('tax0sale')), self.chart.ref('tax0sale'))

    def test_general_rate(self):
        company = self.company_data['company']
        self.assertEqual(self.env['account.tax']._l10n_ve_get_general_rate(company), 16.0)
        move = self.env['account.move'].new({'company_id': company.id})
        self.assertEqual(move._get_general_iva_rate(), 16.0)

    def test_new_tax_takes_the_group_of_its_rate(self):
        general = self._tax('IVA 16 nuevo', 16.0)
        self.assertEqual(general.tax_group_id, self.chart.ref('tax_group_iva_16'))
        self.assertEqual(self._tax('IVA 8 nuevo', 8.0).tax_group_id, self.chart.ref('tax_group_iva_8'))
        self.assertEqual(self._tax('Exento nuevo', 0.0).tax_group_id.l10n_ve_tax_type, 'exempt')
        # A consistent explicit choice is kept
        sdcf = self._tax('Gravado nuevo', 0.0, self.chart.ref('tax_group_iva_gra'))
        self.assertEqual(sdcf.tax_group_id, self.chart.ref('tax_group_iva_gra'))
        # A rate that contradicts the group moves the tax
        general.amount = 0.0
        self.assertEqual(general.tax_group_id.l10n_ve_tax_type, 'exempt')
        sdcf.amount = 31.0
        self.assertEqual(sdcf.tax_group_id, self.chart.ref('tax_group_iva_31'))
        # Groups of another classification or without one are never changed
        municipal = self._tax('Municipal 2', 2.0, self._group('Municipal', 'other'))
        municipal.amount = 0.0
        self.assertEqual(municipal.tax_group_id.l10n_ve_tax_type, 'other')
        unclassified = self._tax('IVA 16 b', 16.0, self._group('Sin clasificar'))
        unclassified.amount = 8.0
        self.assertFalse(unclassified.tax_group_id.l10n_ve_tax_type)

    def test_new_tax_form(self):
        with Form(self.env['account.tax']) as tax_form:
            tax_form.name = 'IVA 31 nuevo'
            tax_form.amount = 31.0
        self.assertEqual(tax_form.record.tax_group_id, self.chart.ref('tax_group_iva_31'))
        self.assertEqual(tax_form.record.l10n_ve_tax_type, 'additional')

    def test_classify_tax_groups(self):
        group = self._group('Mixto')
        general = self._tax('IVA 16 x', 16.0, group)
        general_2 = self._tax('IVA 16 y', 16.0, group)
        reduced = self._tax('IVA 8 x', 8.0, group)
        unknown_general = self._tax('IVA 16 z', 16.0, group)
        unknown_other = self._tax('Otro 2', 2.0, group)
        igtf_like = self._tax('Otro 3', 3.0, group)
        invoice = self._create_invoice_one_line(price_unit=100.0, tax_ids=reduced, post=True)

        su_env = self.env(su=True)
        known = {general.id: 'general', general_2.id: 'general', reduced.id: 'reduced', igtf_like.id: UNCLASSIFIED}
        _classify_tax_groups(su_env, known)

        self.assertEqual(group.l10n_ve_tax_type, 'general')
        self.assertEqual((general | general_2 | unknown_general).tax_group_id, group)
        self.assertEqual(reduced.tax_group_id.l10n_ve_tax_type, 'reduced')
        self.assertEqual(reduced.tax_group_id.name, 'Mixto (Reduced Rate)')
        self.assertEqual(reduced.tax_group_id.company_id, group.company_id)
        self.assertEqual(unknown_other.tax_group_id.name, 'Mixto (Unclassified)')
        self.assertFalse(unknown_other.tax_group_id.l10n_ve_tax_type)
        self.assertEqual(igtf_like.tax_group_id, unknown_other.tax_group_id)
        # The journal items follow their tax
        tax_line = invoice.line_ids.filtered(lambda line: line.tax_line_id == reduced)
        self.assertEqual(tax_line.tax_group_id, reduced.tax_group_id)
        # The chart groups keep the chart classification
        self.assertEqual(self.chart.ref('tax_group_iva_0').l10n_ve_tax_type, 'exempt')
        self.assertEqual(self.chart.ref('tax3sale').tax_group_id, self.chart.ref('tax_group_iva_16'))

        # Running it again changes nothing
        taxes = general | reduced | unknown_other
        groups = [tax.tax_group_id for tax in taxes]
        group_types = [tax_group.l10n_ve_tax_type for tax_group in groups]
        _classify_tax_groups(su_env)
        self.assertEqual([tax.tax_group_id for tax in taxes], groups)
        self.assertEqual([tax_group.l10n_ve_tax_type for tax_group in groups], group_types)

    def test_classify_moves_rated_taxes_out_of_exempt_groups(self):
        """Upgrade from 19.0.1.5.12: the classification column is new and empty, and a tax created by hand
        landed in VAT 0% (the first group of the country) with a rate. Its rate decides, not the group."""
        exempt_group = self.chart.ref('tax_group_iva_0')
        rated = self._tax('IVA 16 en exento', 16.0, exempt_group)
        self.env.flush_all()
        self.env.cr.execute("UPDATE account_tax_group SET l10n_ve_tax_type = NULL WHERE id = %s", [exempt_group.id])
        self.env.invalidate_all()
        _classify_tax_groups(self.env(su=True))
        self.assertEqual(exempt_group.l10n_ve_tax_type, 'exempt')
        self.assertEqual(self.chart.ref('tax0sale').tax_group_id, exempt_group)
        self.assertNotEqual(rated.tax_group_id, exempt_group)
        self.assertFalse(rated.tax_group_id.l10n_ve_tax_type)
        self.assertEqual(rated._l10n_ve_get_iva_class(), 'general')
