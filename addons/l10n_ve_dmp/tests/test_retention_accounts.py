from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.l10n_ve_dmp.models.account_tax_group import IVA_WITHHELD_TAG
from odoo.addons.l10n_ve_dmp.models.chart_template import RETENTION_ACCOUNTS


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestRetentionAccounts(AccountTestInvoicingCommon):
    """Account of the entry of a withholding receipt: the one of the contact, else the one of the settings."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.chart = cls.env['account.chart.template'].with_company(cls.company)
        cls.company.partner_id.write({'wh_iva_agent': True, 'wh_iva_rate': '75'})

    def _receipt(self):
        bill = self._create_invoice(
            move_type='in_invoice', partner_id=self.partner_a.id, post=True,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': 100.0,
                'tax_ids': [Command.set(self.chart.ref('tax3purchase').ids)],
            })],
        )
        return bill._create_retentions('iva')

    def test_chart_sets_the_accounts(self):
        for field_name, xmlid in RETENTION_ACCOUNTS.items():
            self.assertEqual(self.company[field_name], self.chart.ref(xmlid), field_name)

    def test_chart_has_no_withholding_taxes(self):
        self.assertFalse(self.chart.ref('ve_wh_iva_supplier', raise_if_not_found=False))
        self.assertFalse(self.chart.ref('tax_group_wh_iva', raise_if_not_found=False))

    def test_settings_are_the_fallback(self):
        self.assertEqual(self._receipt()._get_withholding_account(), self.company.account_vat_purchase_id)

    def test_contact_goes_first(self):
        account = self.env['account.account'].create({
            'name': 'Retenido por contacto', 'code': 'TESTWH1', 'account_type': 'liability_current', 'reconcile': True,
        })
        self.partner_a.with_company(self.company).iva_purchase_account_id = account
        self.assertEqual(self._receipt()._get_withholding_account(), account)

    def test_branch_uses_its_parent(self):
        account = self.env['account.account'].create({
            'name': 'Retenido por la principal', 'code': 'TESTWH2', 'account_type': 'liability_current', 'reconcile': True,
        })
        self.company.account_islr_purchase_id = account
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        # Creating a branch loads the chart on it when the transaction commits
        self.env.cr.precommit.run()
        receipt = self.env['account.retention'].new({
            'company_id': branch.id, 'type_retention': 'islr', 'type': 'in_invoice', 'partner_id': self.partner_a.id,
        })
        self.assertFalse(branch.account_islr_purchase_id)
        self.assertEqual(receipt._get_withholding_account(), account)

    def test_no_account_is_refused(self):
        receipt = self._receipt()
        self.company.account_vat_purchase_id = False
        with self.assertRaises(UserError):
            receipt._get_withholding_account()

    def _customer_receipt(self, reception=None, emit=True):
        self.partner_a.write({'wh_iva_agent': True, 'wh_iva_rate': '75'})
        invoice = self._create_invoice(
            move_type='out_invoice', partner_id=self.partner_a.id, post=True,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': 100.0,
                'tax_ids': [Command.set(self.chart.ref('tax3sale').ids)],
            })],
        )
        receipt = invoice._create_retentions('iva')
        receipt.write({'code': 'CLIENTE-0001', 'date_reception': reception})
        if emit:
            receipt.action_emit()
        return receipt

    def _withheld_lines(self):
        return self.env['account.move.line'].search([
            ('tax_tag_ids.name', '=', IVA_WITHHELD_TAG), ('company_id', '=', self.company.id),
        ])

    def test_withheld_iva_carries_the_grid(self):
        receipt = self._customer_receipt()
        line = self._withheld_lines()
        self.assertEqual(line.move_id, receipt.move_id)
        self.assertEqual(line.account_id, self.company.account_vat_sale_id)
        # A debit, so the report shows it positive: 16 of IVA, withheld at 75 %
        self.assertAlmostEqual(line.balance, 12.0)

    def test_receipts_of_vendors_carry_no_grid(self):
        receipt = self._receipt()
        receipt.action_emit()
        self.assertFalse(receipt.move_id.line_ids.tax_tag_ids)
        self.assertFalse(self._withheld_lines())

    def test_withheld_iva_entry_takes_the_reception_date(self):
        reception = fields.Date.add(fields.Date.context_today(self.company), days=20)
        receipt = self._customer_receipt(reception)
        self.assertEqual(receipt.move_id.date, reception)
        self.assertEqual(receipt.date_accounting, reception)

    def test_cancelling_reverses_the_grid_in_its_own_period(self):
        today = fields.Date.context_today(self.company)
        reception = fields.Date.add(today, days=20)
        receipt = self._customer_receipt(reception)
        self.env['account.retention.cancel.wizard'].create({
            'retention_id': receipt.id, 'reason': 'Prueba',
        }).action_confirm_cancel()
        entry, reversal = self._withheld_lines().sorted('id')
        self.assertEqual((entry.date, entry.balance), (reception, 12.0))
        self.assertEqual((reversal.date, reversal.balance), (today, -12.0))

    def test_reception_date_of_an_emitted_receipt_cannot_change(self):
        reception = fields.Date.add(fields.Date.context_today(self.company), days=20)
        receipt = self._customer_receipt(reception)
        with self.assertRaises(UserError):
            receipt.date_reception = fields.Date.add(reception, days=1)
        # Writing the date it already has changes nothing
        receipt.date_reception = reception
        self.assertEqual(receipt.move_id.date, reception)

    def test_reception_date_in_a_locked_period_is_refused(self):
        receipt = self._customer_receipt(emit=False)
        self.company.tax_lock_date = fields.Date.context_today(self.company)
        with self.assertRaises(UserError):
            receipt.action_emit()
        self.assertEqual(receipt.state, 'draft')

    def test_entry_uses_the_account(self):
        receipt = self._receipt()
        receipt.action_emit()
        self.assertEqual(receipt.state, 'emitted')
        line = receipt.move_id.line_ids.filtered(lambda line: line.account_id == self.company.account_vat_purchase_id)
        # 16 of IVA, withheld at 75 %
        self.assertAlmostEqual(abs(line.balance), 12.0)
