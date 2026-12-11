from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.l10n_ve_dmp.models.account_move import normalize_control_number


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestControlNumber(AccountTestInvoicingCommon):
    """Control number of the fiscal documents: taken from the sequence of the sales journal when it is
    automatic, and never repeated by the sales of the taxpayer or the documents of a vendor."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.sale_journal = cls.company_data['default_journal_sale']

    def _document(self, move_type, control_number=False, partner=None, post=True):
        return self._create_invoice(
            move_type=move_type, partner_id=(partner or self.partner_a).id, post=post,
            control_number=control_number or None,
            # Vendor credit notes carry the number of the vendor in the reference
            ref='NC-0001' if move_type == 'in_refund' else None,
            invoice_line_ids=[Command.create({
                'product_id': self.product_a.id, 'quantity': 1, 'price_unit': 100.0, 'tax_ids': [Command.clear()],
            })],
        )

    def test_normalization(self):
        self.assertEqual(normalize_control_number('00-00000123'), '123')
        self.assertEqual(normalize_control_number(' 0000000123 '), '123')
        self.assertEqual(normalize_control_number('a-0012'), 'A0012')
        self.assertFalse(normalize_control_number('00-'))
        self.assertFalse(normalize_control_number(False))
        # Placeholders are no number
        self.assertFalse(normalize_control_number('S/N'))
        self.assertFalse(normalize_control_number('N/A'))

    def test_placeholders_may_repeat(self):
        self._document('in_invoice', 'S/N')
        self.assertEqual(self._document('in_invoice', 'S/N').state, 'posted')

    def test_automatic_number_on_post(self):
        self.sale_journal.control_number_auto = True
        sequence = self.sale_journal.control_number_sequence_id
        self.assertEqual((sequence.implementation, sequence.prefix, sequence.padding), ('no_gap', '00-', 8))
        first = self._document('out_invoice')
        second = self._document('out_invoice')
        self.assertEqual(first.control_number, '00-00000001')
        self.assertEqual(second.control_number, '00-00000002')
        self.assertEqual(self.sale_journal.control_number_next, 3)

    def test_draft_gets_no_number(self):
        self.sale_journal.control_number_auto = True
        draft = self._document('out_invoice', post=False)
        self.assertFalse(draft.control_number)
        self.assertEqual(self.sale_journal.control_number_next, 1)

    def test_typed_number_is_kept(self):
        self.sale_journal.control_number_auto = True
        invoice = self._document('out_invoice', '00-00000500')
        self.assertEqual(invoice.control_number, '00-00000500')
        self.assertEqual(self.sale_journal.control_number_next, 1)

    def test_next_number_is_set_on_the_journal(self):
        self.sale_journal.control_number_auto = True
        self.sale_journal.control_number_next = 250
        self.assertEqual(self._document('out_invoice').control_number, '00-00000250')
        self.assertEqual(self.sale_journal.control_number_next, 251)

    def test_next_number_written_with_the_option(self):
        self.sale_journal.write({'control_number_auto': True, 'control_number_next': 300})
        self.assertEqual(self._document('out_invoice').control_number, '00-00000300')

    def test_journals_share_the_sequence(self):
        self.sale_journal.control_number_auto = True
        other_journal = self.sale_journal.copy({'name': 'Ventas 2', 'code': 'VEN2', 'control_number_auto': False})
        self.assertFalse(other_journal.control_number_sequence_id)
        other_journal.control_number_auto = True
        self.assertEqual(other_journal.control_number_sequence_id, self.sale_journal.control_number_sequence_id)
        self._document('out_invoice')
        invoice = self._create_invoice(
            move_type='out_invoice', partner_id=self.partner_a.id, journal_id=other_journal.id, post=True,
            invoice_line_ids=[Command.create({'product_id': self.product_a.id, 'price_unit': 100.0, 'tax_ids': [Command.clear()]})],
        )
        self.assertEqual(invoice.control_number, '00-00000002')

    def test_branch_uses_the_sequence_of_its_root(self):
        self.sale_journal.control_number_auto = True
        branch = self.env['res.company'].create({'name': 'Sucursal', 'parent_id': self.company.id})
        branch_journal = self.env['account.journal'].sudo().create({
            'name': 'Ventas sucursal', 'code': 'VSUC', 'type': 'sale', 'company_id': branch.id, 'control_number_auto': True,
        })
        self.assertEqual(branch_journal.control_number_sequence_id, self.sale_journal.control_number_sequence_id)

    def test_sequence_deleted_is_created_again(self):
        self.sale_journal.control_number_auto = True
        self.sale_journal.control_number_sequence_id.unlink()
        self.assertEqual(self._document('out_invoice').control_number, '00-00000001')
        self.assertTrue(self.sale_journal.control_number_sequence_id)

    def test_credit_note_gets_a_number(self):
        self.sale_journal.control_number_auto = True
        invoice = self._document('out_invoice')
        credit_note = invoice._reverse_moves(cancel=True)
        self.assertEqual(credit_note.state, 'posted')
        self.assertEqual(credit_note.control_number, '00-00000002')

    def test_number_kept_when_posted_again(self):
        self.sale_journal.control_number_auto = True
        invoice = self._document('out_invoice')
        invoice.button_draft()
        invoice.action_post()
        self.assertEqual(invoice.control_number, '00-00000001')
        self.assertEqual(self.sale_journal.control_number_next, 2)

    def test_manual_journal_assigns_nothing(self):
        self.assertFalse(self._document('out_invoice').control_number)

    def test_sales_number_is_unique(self):
        self._document('out_invoice', '00-00000010')
        # The same number written another way, on a credit note
        with self.assertRaises(ValidationError):
            self._document('out_refund', '0000000010')

    def test_drafts_may_repeat(self):
        self._document('out_invoice', '00-00000011')
        draft = self._document('out_invoice', '00-00000011', post=False)
        with self.assertRaises(ValidationError):
            draft.action_post()

    def test_cancelled_sale_keeps_its_number(self):
        invoice = self._document('out_invoice', '00-00000012')
        invoice.button_draft()
        invoice.button_cancel()
        with self.assertRaises(ValidationError):
            self._document('out_invoice', '00-00000012')

    def test_sale_cancelled_before_posting_frees_the_number(self):
        draft = self._document('out_invoice', '00-00000013', post=False)
        draft.button_cancel()
        self.assertEqual(self._document('out_invoice', '00-00000013').control_number, '00-00000013')

    def test_automatic_number_already_used_is_refused(self):
        self._document('out_invoice', '00-00000001')
        self.sale_journal.control_number_auto = True
        with self.assertRaisesRegex(UserError, 'Set the next control number'):
            self._document('out_invoice')

    def test_numbered_sale_is_cancelled_not_deleted(self):
        self.sale_journal.control_number_auto = True
        invoice = self._document('out_invoice')
        invoice.button_draft()
        with self.assertRaisesRegex(UserError, '00-00000001'):
            invoice.unlink()

    def test_draft_with_a_typed_number_can_be_deleted(self):
        draft = self._document('out_invoice', '00-00000030', post=False)
        draft.unlink()
        self.assertFalse(draft.exists())

    def test_vendor_number_is_unique_by_vendor(self):
        self._document('in_invoice', '00-00000020')
        # Another vendor numbers its own documents
        self._document('in_invoice', '00-00000020', partner=self.partner_b)
        with self.assertRaises(ValidationError):
            self._document('in_refund', '20')

    def test_cancelled_bill_frees_the_number(self):
        bill = self._document('in_invoice', '00-00000021')
        bill.button_draft()
        bill.button_cancel()
        self.assertEqual(self._document('in_invoice', '00-00000021').state, 'posted')

    def test_sales_and_purchases_do_not_mix(self):
        self._document('out_invoice', '00-00000022')
        self.assertEqual(self._document('in_invoice', '00-00000022').state, 'posted')
