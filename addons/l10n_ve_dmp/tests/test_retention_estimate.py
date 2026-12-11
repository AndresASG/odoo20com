from odoo import Command
from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestRetentionEstimate(AccountTestInvoicingCommon):
    """Withholdings shown on the invoice before their receipts exist, and the total net of them."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.chart = cls.env['account.chart.template'].with_company(cls.company)
        cls.company.partner_id.write({'wh_iva_agent': True, 'wh_iva_rate': '75'})
        # Receipts only when a test generates them
        cls.company.write({'retention_auto_iva': False, 'retention_auto_islr': False})
        cls.purchase_tax = cls.chart.ref('tax3purchase')
        cls.sale_tax = cls.chart.ref('tax3sale')
        # Tax Unit in force whatever the date of the test, ISLR concept at 3 % without minimum nor subtrahend
        cls.env['account.wh.ut'].create({'date': '2000-01-01', 'amount': 10.0})
        cls.concept = cls.env['account.wh.islr.concept'].create({
            'name': 'Servicios de prueba',
            'rate_ids': [Command.create({'name': name, 'code': f'T{name}', 'wh_perc': 3.0}) for name in ('PNRE', 'PJDO')],
        })

    def _bill(self, post=True, currency=None, concept=None, price_unit=1000.0):
        return self._create_invoice(
            move_type='in_invoice', partner_id=self.partner_a.id, post=post, currency_id=(currency or self.company.currency_id).id,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': price_unit,
                'tax_ids': [Command.set(self.purchase_tax.ids)],
                'islr_concept_id': concept and concept.id,
            })],
        )

    def test_draft_bill_shows_the_iva_to_withhold(self):
        bill = self._bill(post=False)
        # 160 of IVA withheld at 75 %
        self.assertAlmostEqual(bill.iva_retention_estimate, 120.0)
        self.assertAlmostEqual(bill.retention_total, 120.0)
        self.assertTrue(bill.retention_estimated)
        self.assertAlmostEqual(bill.amount_net_after_retention, 1160.0 - 120.0)

    def test_company_not_agent_shows_nothing(self):
        self.company.partner_id.wh_iva_agent = False
        self.company.partner_id.islr_withholding_agent = False
        bill = self._bill()
        self.assertFalse(bill.retention_total)
        self.assertAlmostEqual(bill.amount_net_after_retention, bill.amount_total)

    def test_receipt_replaces_the_estimate(self):
        bill = self._bill()
        estimate = bill.iva_retention_estimate
        receipt = bill._create_retentions('iva')
        self.assertFalse(bill.iva_retention_estimate)
        self.assertAlmostEqual(bill.iva_retention_amount, estimate)
        self.assertAlmostEqual(bill.retention_total, estimate)
        # A draft receipt can still change
        self.assertTrue(bill.retention_estimated)
        receipt.action_emit()
        self.assertFalse(bill.retention_estimated)
        self.assertAlmostEqual(bill.amount_net_after_retention, bill.amount_total - estimate)
        self.assertAlmostEqual(bill.amount_residual, bill.amount_net_after_retention)

    def test_estimate_in_a_foreign_currency_matches_the_receipt(self):
        currency = self.setup_other_currency('EUR', rates=[('1900-01-01', 0.3)])
        bill = self._bill(currency=currency, price_unit=100.0)
        estimate = bill.iva_retention_estimate
        self.assertTrue(estimate)
        bill._create_retentions('iva')
        self.assertAlmostEqual(bill.iva_retention_amount, estimate, places=2)

    def test_islr_is_estimated(self):
        bill = self._bill(concept=self.concept)
        self.assertAlmostEqual(bill.islr_retention_estimate, 30.0)
        self.assertAlmostEqual(bill.retention_total, 120.0 + 30.0)
        self.assertFalse(bill.retention_estimate_warning)

    def test_islr_tarifa_2_is_not_estimated(self):
        self.concept.rate_ids.write({'tariff': 'tarifa_2'})
        bill = self._bill(concept=self.concept)
        self.assertFalse(bill.islr_retention_estimate)
        self.assertIn('Tarifa N° 2', bill.retention_estimate_warning)
        self.assertTrue(bill.retention_estimated)

    def test_concept_without_rate_says_why(self):
        concept = self.env['account.wh.islr.concept'].create({'name': 'Sin tarifa'})
        bill = self._bill(concept=concept)
        self.assertFalse(bill.islr_retention_estimate)
        self.assertIn('ISLR', bill.retention_estimate_warning)
        self.assertAlmostEqual(bill.retention_total, 120.0)

    def test_no_islr_estimate_on_sales(self):
        # Customers are ISLR agents by default: the invoice shows it once their receipt is generated
        invoice = self._create_invoice(
            move_type='out_invoice', partner_id=self.partner_a.id,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': 1000.0,
                'tax_ids': [Command.clear()], 'islr_concept_id': self.concept.id,
            })],
        )
        self.assertFalse(invoice.islr_retention_estimate)
        self.assertFalse(invoice.retention_total)

    def test_municipal_is_estimated(self):
        self.company.aplicar_retencion_municipal = True
        self.partner_a.porc_reten_muni = 1.0
        bill = self._bill()
        base = bill.amount_total if self.company.aplicar_sobre == 'amount_total' else bill.amount_untaxed
        self.assertAlmostEqual(bill.municipal_retention_estimate, base / 100)
        self.assertAlmostEqual(bill.retention_total, 120.0 + base / 100)

    def test_nothing_to_withhold_ends_the_estimate(self):
        bill = self._bill(concept=self.concept)
        bill.islr_withholding_none = True
        self.assertFalse(bill.islr_retention_estimate)

    def test_cancelled_invoice_shows_nothing(self):
        bill = self._bill()
        bill.button_draft()
        bill.button_cancel()
        self.assertFalse(bill.retention_total)

    def test_customer_agent_withholds_on_sales(self):
        self.partner_a.write({'wh_iva_agent': True, 'wh_iva_rate': '100'})
        invoice = self._create_invoice(
            move_type='out_invoice', partner_id=self.partner_a.id, post=True,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': 100.0,
                'tax_ids': [Command.set(self.sale_tax.ids)],
            })],
        )
        self.assertAlmostEqual(invoice.iva_retention_estimate, 16.0)
        self.assertAlmostEqual(invoice.amount_net_after_retention, 100.0)

    def test_estimate_follows_the_form(self):
        with Form(self.env['account.move'].with_context(default_move_type='in_invoice')) as bill:
            bill.partner_id = self.partner_a
            bill.invoice_date = '2026-01-15'
            with bill.invoice_line_ids.new() as line:
                line.product_id = self.product_a
                line.price_unit = 200.0
                line.tax_ids.clear()
                line.tax_ids.add(self.purchase_tax)
            self.assertAlmostEqual(bill.iva_retention_estimate, 24.0)
            with bill.invoice_line_ids.edit(0) as line:
                line.price_unit = 400.0
            self.assertAlmostEqual(bill.iva_retention_estimate, 48.0)
