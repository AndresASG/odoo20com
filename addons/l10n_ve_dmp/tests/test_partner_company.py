from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestPartnerCompany(AccountTestInvoicingCommon):
    """Withholding data of the contacts (Retenciones tab), one value per company."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.company_2 = cls.setup_other_company()['company']
        cls.Move = cls.env['account.move']

    def _customer_invoice(self, company):
        return self.Move.new({'move_type': 'out_invoice', 'company_id': company.id, 'partner_id': self.partner_a.id})

    def test_customer_is_an_agent_for_one_company(self):
        self.partner_a.with_company(self.company).write({'wh_iva_agent': True, 'wh_iva_rate': '75'})
        self.assertFalse(self.partner_a.with_company(self.company_2).wh_iva_agent)
        self.assertTrue(self._customer_invoice(self.company)._is_withholding_agent('iva'))
        self.assertFalse(self._customer_invoice(self.company_2)._is_withholding_agent('iva'))
        agents = self.Move._get_withholding_agent_partner_ids('wh_iva_agent')
        self.assertIn(self.partner_a.id, agents[self.company.id])
        self.assertNotIn(self.partner_a.id, agents[self.company_2.id])

    def test_rate_of_the_company_of_the_invoice(self):
        self.partner_a.with_company(self.company).write({'wh_iva_agent': True, 'wh_iva_rate': '75'})
        self.partner_a.with_company(self.company_2).write({'wh_iva_agent': True, 'wh_iva_rate': '100'})
        self.assertEqual(self.partner_a.with_company(self.company).wh_iva_rate, '75')
        self.assertEqual(self.partner_a.with_company(self.company_2).wh_iva_rate, '100')

    def test_municipal_data_per_company(self):
        self.partner_a.with_company(self.company).write({
            'agente_retencion_mun': True, 'porc_reten_muni': 2.0, 'licencia_municipal': 'LIC-1',
        })
        partner_2 = self.partner_a.with_company(self.company_2)
        self.assertFalse(partner_2.agente_retencion_mun)
        self.assertFalse(partner_2.porc_reten_muni)
        self.assertFalse(partner_2.licencia_municipal)
        self.assertTrue(self._customer_invoice(self.company).partner_municipal_agent)
        self.assertFalse(self._customer_invoice(self.company_2).partner_municipal_agent)

    def test_islr_agent_by_default_in_every_company(self):
        partner = self.env['res.partner'].with_company(self.company).create({'name': 'Proveedor nuevo'})
        self.assertTrue(partner.islr_withholding_agent)
        self.assertTrue(partner.with_company(self.company_2).islr_withholding_agent)
        partner.with_company(self.company_2).islr_withholding_agent = False
        self.assertTrue(partner.with_company(self.company).islr_withholding_agent)

    def test_branch_starts_with_the_data_of_its_parent(self):
        self.partner_a.with_company(self.company).write({'wh_iva_agent': True, 'wh_iva_rate': '100', 'porc_reten_muni': 1.5})
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        partner_branch = self.partner_a.with_company(branch)
        self.assertTrue(partner_branch.wh_iva_agent)
        self.assertEqual(partner_branch.wh_iva_rate, '100')
        self.assertEqual(partner_branch.porc_reten_muni, 1.5)
        # Its own afterwards
        partner_branch.write({'wh_iva_agent': False, 'wh_iva_rate': False})
        self.assertTrue(self.partner_a.with_company(self.company).wh_iva_agent)

    def test_what_the_contact_is_stays_shared(self):
        self.partner_a.with_company(self.company).contribuyente_seniat = 'especial'
        self.assertEqual(self.partner_a.with_company(self.company_2).contribuyente_seniat, 'especial')
