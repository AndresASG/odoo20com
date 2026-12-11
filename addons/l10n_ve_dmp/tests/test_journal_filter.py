from datetime import date

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestJournalFilter(AccountTestInvoicingCommon):
    """Filtering fiscal books (purchase & sale) and SENIAT withholding files (IVA TXT & ISLR XML)
    by ``journal_ids``, falling back to all journals when none are selected."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.company.write({
            'retention_auto_iva': False,
            'retention_auto_islr': False,
        })
        cls.company.partner_id.write({
            'vat': 'J309876543',
            'wh_iva_agent': True,
            'wh_iva_rate': '75',
            'islr_withholding_agent': True,
        })
        cls.venezuela = cls.env.ref('base.ve')
        cls.state = cls.env['res.country.state'].search([('country_id', '=', cls.venezuela.id)], limit=1)
        cls.env['account.wh.ut'].create({'date': '2000-01-01', 'amount': 10.0})

        cls.concept = cls.env['account.wh.islr.concept'].create({
            'name': 'Servicios filtro diarios',
            'rate_ids': [Command.create({'name': 'PJDO', 'code': '055', 'wh_perc': 2.0})],
        })

        Partner = cls.env['res.partner'].with_company(cls.company)
        cls.vendor = Partner.create({
            'name': 'Proveedor Diarios C.A.',
            'vat': 'J401234565',
            'country_id': cls.venezuela.id,
            'state_id': cls.state.id,
            'islr_person_type': 'pjdo',
            'wh_iva_rate': '75',
        })
        cls.customer = Partner.create({
            'name': 'Cliente Diarios C.A.',
            'vat': 'J312345670',
            'country_id': cls.venezuela.id,
            'state_id': cls.state.id,
            'islr_person_type': 'pjdo',
            'wh_iva_agent': True,
            'wh_iva_rate': '75',
        })

        Journal = cls.env['account.journal'].with_company(cls.company)
        cls.purchase_journal_1 = cls.company_data['default_journal_purchase']
        cls.purchase_journal_2 = Journal.create({
            'name': 'Compras Secundario',
            'code': 'CMP2',
            'type': 'purchase',
            'company_id': cls.company.id,
        })
        cls.sale_journal_1 = cls.company_data['default_journal_sale']
        cls.sale_journal_2 = Journal.create({
            'name': 'Ventas Secundario',
            'code': 'VTA2',
            'type': 'sale',
            'company_id': cls.company.id,
        })

        Chart = cls.env['account.chart.template'].with_company(cls.company)
        cls.tax_purchase = Chart.ref('tax3purchase')
        cls.tax_sale = Chart.ref('tax3sale')
        cls.op_date = date(2026, 5, 10)

    def _create_bill(self, journal, ref, control, price_unit=1000.0):
        return self._create_invoice(
            move_type='in_invoice',
            partner_id=self.vendor.id,
            journal_id=journal.id,
            invoice_date=self.op_date,
            date=self.op_date,
            ref=ref,
            control_number=control,
            currency_id=self.company.currency_id.id,
            post=True,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id,
                'quantity': 1,
                'price_unit': price_unit,
                'tax_ids': [Command.set(self.tax_purchase.ids)],
                'islr_concept_id': self.concept.id,
            })],
        )

    def _create_sale_invoice(self, journal, control, price_unit=1000.0):
        return self._create_invoice(
            move_type='out_invoice',
            partner_id=self.customer.id,
            journal_id=journal.id,
            invoice_date=self.op_date,
            date=self.op_date,
            control_number=control,
            currency_id=self.company.currency_id.id,
            post=True,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id,
                'quantity': 1,
                'price_unit': price_unit,
                'tax_ids': [Command.set(self.tax_sale.ids)],
            })],
        )

    def test_purchase_book_journal_filter_and_all_when_empty(self):
        bill1 = self._create_bill(self.purchase_journal_1, 'FAC-P1', '00-00010001')
        bill2 = self._create_bill(self.purchase_journal_2, 'FAC-P2', '00-00010002')
        ret1 = bill1._create_retentions('iva')
        ret1.write({'date_emision': self.op_date, 'date_accounting': self.op_date})
        ret1.action_emit()
        ret2 = bill2._create_retentions('iva')
        ret2.write({'date_emision': self.op_date, 'date_accounting': self.op_date})
        ret2.action_emit()

        book = self.env['account.ve.book'].with_company(self.company).create({
            'name': 'Libro Compras Mayo',
            'book_type': 'purchase',
            'date_from': date(2026, 5, 1),
            'date_to': date(2026, 5, 31),
        })
        # Empty journal_ids -> includes both purchase journals
        book.action_update_book()
        self.assertEqual(book.line_ids.mapped('move_id'), bill1 | bill2)
        self.assertEqual(book.retention_ids.mapped('retention_id'), ret1 | ret2)

        # Restrict to purchase_journal_2 -> clears book and reloads only bill2/ret2
        book.journal_ids = [Command.set(self.purchase_journal_2.ids)]
        self.assertFalse(book.line_ids)
        book.action_update_book()
        self.assertEqual(book.line_ids.mapped('move_id'), bill2)
        self.assertEqual(book.retention_ids.mapped('retention_id'), ret2)

        # Rejects sale journal on a purchase book
        with self.assertRaises(ValidationError):
            book.journal_ids = [Command.set(self.sale_journal_1.ids)]

    def test_sales_book_journal_filter_and_all_when_empty(self):
        inv1 = self._create_sale_invoice(self.sale_journal_1, '00-00020001')
        inv2 = self._create_sale_invoice(self.sale_journal_2, '00-00020002')

        book = self.env['account.ve.book'].with_company(self.company).create({
            'name': 'Libro Ventas Mayo',
            'book_type': 'sale',
            'date_from': date(2026, 5, 1),
            'date_to': date(2026, 5, 31),
        })
        # Empty journal_ids -> includes both sale journals
        book.action_update_book()
        self.assertEqual(book.line_ids.mapped('move_id'), inv1 | inv2)

        # Restrict to sale_journal_1
        book.journal_ids = [Command.set(self.sale_journal_1.ids)]
        book.action_update_book()
        self.assertEqual(book.line_ids.mapped('move_id'), inv1)

        # Rejects purchase journal on a sales book
        with self.assertRaises(ValidationError):
            book.journal_ids = [Command.set(self.purchase_journal_1.ids)]

    def test_seniat_files_journal_filter_iva_txt_and_islr_xml(self):
        bill1 = self._create_bill(self.purchase_journal_1, 'FAC-S1', '00-00030001', price_unit=1000.0)
        bill2 = self._create_bill(self.purchase_journal_2, 'FAC-S2', '00-00030002', price_unit=2000.0)
        # Single multi-invoice IVA receipt spanning both journals
        ret_iva = (bill1 | bill2)._create_retentions('iva')
        ret_iva.write({'date_emision': self.op_date, 'date_accounting': self.op_date})
        ret_iva.action_emit()

        ret_islr1 = bill1._create_retentions('islr')
        ret_islr1.write({'date_emision': self.op_date, 'date_accounting': self.op_date})
        ret_islr1.action_emit()
        ret_islr2 = bill2._create_retentions('islr')
        ret_islr2.write({'date_emision': self.op_date, 'date_accounting': self.op_date})
        ret_islr2.action_emit()

        Wizard = self.env['account.ve.seniat.file'].with_company(self.company)

        # IVA TXT without journal filter -> both invoices included
        wiz_all = Wizard.create({'file_type': 'iva_txt', 'year': 2026, 'month': '05', 'fortnight': '1'})
        txt_all = wiz_all._get_iva_txt()
        self.assertIn('FACS1', txt_all)
        self.assertIn('FACS2', txt_all)

        # IVA TXT filtered to purchase_journal_1 -> only bill1 line emitted
        wiz_j1 = Wizard.create({
            'file_type': 'iva_txt', 'year': 2026, 'month': '05', 'fortnight': '1',
            'journal_ids': [Command.set(self.purchase_journal_1.ids)],
        })
        txt_j1 = wiz_j1._get_iva_txt()
        self.assertIn('FACS1', txt_j1)
        self.assertNotIn('FACS2', txt_j1)

        # ISLR XML filtered to purchase_journal_2 -> only bill2 row emitted
        wiz_islr = Wizard.create({
            'file_type': 'islr_xml', 'year': 2026, 'month': '05',
            'journal_ids': [Command.set(self.purchase_journal_2.ids)],
        })
        xml_j2 = wiz_islr._get_islr_xml().decode('ISO-8859-1')
        self.assertIn('FACS2', xml_j2)
        self.assertNotIn('FACS1', xml_j2)

        # Rejects sale journal on purchase SENIAT file types
        with self.assertRaises(ValidationError):
            Wizard.create({
                'file_type': 'iva_txt', 'year': 2026, 'month': '05', 'fortnight': '1',
                'journal_ids': [Command.set(self.sale_journal_1.ids)],
            })
