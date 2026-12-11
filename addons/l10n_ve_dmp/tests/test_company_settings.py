from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestCompanySettings(AccountTestInvoicingCommon):
    """Localization settings on the company form, one set per company, and the data of each company kept apart."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.company_2 = cls.setup_other_company()['company']
        cls.chart = cls.env['account.chart.template'].with_company(cls.company)

    def test_agent_is_set_on_the_company(self):
        self.company.partner_id.write({'wh_iva_agent': False, 'wh_iva_rate': False})
        self.company.l10n_ve_wh_iva_agent = True
        self.assertTrue(self.company.partner_id.wh_iva_agent)
        # A contact marked as agent needs a rate: the company gets the general one
        self.assertEqual(self.company.partner_id.wh_iva_rate, '75')
        self.company.l10n_ve_islr_agent = False
        self.assertFalse(self.company.partner_id.islr_withholding_agent)

    def test_agent_of_one_company_only(self):
        self.company.l10n_ve_wh_iva_agent = True
        self.company_2.l10n_ve_wh_iva_agent = False
        self.assertTrue(self.company.l10n_ve_wh_iva_agent)
        self.assertFalse(self.company_2.l10n_ve_wh_iva_agent)

    def test_purchase_refused_names_the_company(self):
        self.company.l10n_ve_wh_iva_agent = False
        bill = self._create_invoice(
            move_type='in_invoice', partner_id=self.partner_a.id, post=True,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': 100.0,
                'tax_ids': [Command.set(self.chart.ref('tax3purchase').ids)],
            })],
        )
        with self.assertRaisesRegex(UserError, 'Venezuelan Localization'):
            bill._create_retentions('iva')

    def test_journal_of_another_company_is_refused(self):
        journal_2 = self.env['account.journal'].search([('company_id', '=', self.company_2.id), ('type', '=', 'general')], limit=1)
        with self.assertRaises(ValidationError):
            self.company.journal_vat_purchase_id = journal_2

    def test_account_of_another_company_is_refused(self):
        account_2 = self.env['account.account'].with_company(self.company_2).create({
            'name': 'Retenciones otra compañía', 'code': 'TESTWH9', 'account_type': 'liability_current', 'reconcile': True,
        })
        with self.assertRaises(ValidationError):
            self.company.account_vat_purchase_id = account_2

    def test_branch_takes_the_settings_of_its_parent(self):
        self.company.write({'retention_auto_iva': True, 'aplicar_retencion_municipal': True})
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        self.assertTrue(branch.retention_auto_iva)
        self.assertTrue(branch.aplicar_retencion_municipal)
        # Its own afterwards
        branch.retention_auto_iva = False
        self.assertTrue(self.company.retention_auto_iva)

    def test_branch_made_in_the_form_takes_them_too(self):
        # The form sends every field of a new record: the settings come from the onchange of the parent
        self.company.write({'retention_auto_iva': True, 'retention_auto_islr': True})
        with Form(self.env['res.company'].with_context(default_parent_id=self.company.id)) as form:
            form.name = 'Sucursal formulario'
        branch = form.record
        self.assertEqual(branch.parent_id, self.company)
        self.assertTrue(branch.retention_auto_iva)
        self.assertTrue(branch.retention_auto_islr)

    def test_branch_is_an_agent_as_its_root(self):
        self.company.l10n_ve_wh_iva_agent = True
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        self.assertTrue(branch.l10n_ve_wh_iva_agent)
        bill = self.env['account.move'].new({'move_type': 'in_invoice', 'company_id': branch.id})
        self.assertTrue(bill._is_withholding_agent('iva'))
        self.assertIn(branch.id, self.env['account.move']._get_withholding_agent_company_ids('wh_iva_agent'))
        # Its root decides, whatever its own contact says
        self.company.l10n_ve_wh_iva_agent = False
        self.assertFalse(branch.l10n_ve_wh_iva_agent)
        self.assertFalse(bill._is_withholding_agent('iva'))
        self.assertNotIn(branch.id, self.env['account.move']._get_withholding_agent_company_ids('wh_iva_agent'))

    def test_new_company_keeps_the_islr_default(self):
        # Contacts are ISLR agents by default: a company made in the form too
        with Form(self.env['res.company']) as form:
            form.name = 'Otra compañía'
        self.assertTrue(form.record.partner_id.islr_withholding_agent)

    def test_branch_signs_with_the_representative_of_its_root(self):
        self.company.write({'representante_legal': 'Ana Pérez', 'representante_cedula': 'V12345678'})
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        self.assertEqual(branch._l10n_ve_get_legal_representative_company(), self.company)
        branch.representante_legal = 'Luis Gómez'
        self.assertEqual(branch._l10n_ve_get_legal_representative_company(), branch)

    def test_branch_uses_the_journals_of_its_parent(self):
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        # Creating a branch loads the chart on it when the transaction commits
        self.env.cr.precommit.run()
        self.assertFalse(branch.journal_vat_purchase_id)
        Retention = self.env['account.retention']
        self.assertEqual(Retention._get_retention_journal(branch, 'iva', False), self.company.journal_vat_purchase_id)
        journal = self.env['account.journal'].create({'name': 'Retenciones nuevas', 'code': 'RETN', 'type': 'general'})
        self.company.journal_vat_purchase_id = journal
        self.assertEqual(Retention._get_retention_journal(branch, 'iva', False), journal)

    def test_municipal_account_of_the_contact_by_company(self):
        account = self.env['account.account'].create({
            'name': 'Retención municipal contacto', 'code': 'TESTWH8', 'account_type': 'liability_current', 'reconcile': True,
        })
        self.partner_a.with_company(self.company).muni_account = account
        self.assertEqual(self.partner_a.with_company(self.company).muni_account, account)
        self.assertFalse(self.partner_a.with_company(self.company_2).muni_account)

    def test_each_company_sees_its_own_concepts(self):
        concept_2 = self.env['account.wh.municipal.rates'].sudo().create({
            'code': 'M2', 'name': 'Concepto de la otra compañía', 'rate': 1.0, 'company_id': self.company_2.id,
        })
        Rates = self.env['account.wh.municipal.rates']
        self.assertNotIn(concept_2, Rates.with_context(allowed_company_ids=self.company.ids).search([]))
        self.assertIn(concept_2, Rates.with_context(allowed_company_ids=self.company_2.ids).search([]))

    def test_each_company_sees_its_own_receipts(self):
        journal_2 = self.env['account.journal'].search([('company_id', '=', self.company_2.id), ('type', '=', 'general')], limit=1)
        receipt_2 = self.env['account.retention'].sudo().create({
            'company_id': self.company_2.id, 'type_retention': 'iva', 'type': 'in_invoice',
            'partner_id': self.partner_a.id, 'journal_id': journal_2.id, 'currency_id': self.company_2.currency_id.id,
        })
        Retention = self.env['account.retention']
        self.assertNotIn(receipt_2, Retention.with_context(allowed_company_ids=self.company.ids).search([]))
        self.assertIn(receipt_2, Retention.with_context(allowed_company_ids=self.company_2.ids).search([]))

    def test_book_needs_the_branches_selected(self):
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        book = self.env['account.ve.book'].create({
            'name': 'Libro de ventas enero', 'company_id': self.company.id, 'book_type': 'sale',
            'date_from': '2026-01-01', 'date_to': '2026-01-31',
        })
        with self.assertRaisesRegex(UserError, branch.name):
            book.with_context(allowed_company_ids=self.company.ids).action_update_book()
        book.with_context(allowed_company_ids=(self.company | branch).ids).action_update_book()
        self.assertTrue(book.last_update)

    def test_settings_open_the_company(self):
        settings = self.env['res.config.settings'].create({})
        action = settings.action_open_l10n_ve_company()
        self.assertEqual((action['res_model'], action['res_id']), ('res.company', self.env.company.id))
