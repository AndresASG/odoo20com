from odoo import api, fields, models


class AccountMoveReversal(models.TransientModel):
    _inherit = 'account.move.reversal'

    l10n_ve_is_purchase = fields.Boolean(compute='_compute_l10n_ve_is_purchase')
    l10n_ve_partner_document_number = fields.Char(
        string='Vendor Document Number',
        help='Number the vendor gave the credit note. It is the reference of the credit note and the number '
             'the purchase book and the withholding receipts print.',
    )

    @api.depends('move_ids')
    def _compute_l10n_ve_is_purchase(self):
        for wizard in self:
            wizard.l10n_ve_is_purchase = len(wizard.move_ids) == 1 and wizard.move_ids.is_purchase_document()

    def _prepare_default_reversal(self, move):
        values = super()._prepare_default_reversal(move)
        if move.is_purchase_document() and move.company_id._l10n_ve_dmp_is_enabled():
            # Not Odoo's "Reversal of: ..." text: the vendor's number, typed here or on the credit note
            values['ref'] = self.l10n_ve_partner_document_number if self.l10n_ve_is_purchase else False
        return values


class AccountDebitNote(models.TransientModel):
    _inherit = 'account.debit.note'

    l10n_ve_is_purchase = fields.Boolean(compute='_compute_l10n_ve_is_purchase')
    l10n_ve_partner_document_number = fields.Char(
        string='Vendor Document Number',
        help='Number the vendor gave the debit note. It is the reference of the debit note and the number '
             'the purchase book and the withholding receipts print.',
    )

    @api.depends('move_ids')
    def _compute_l10n_ve_is_purchase(self):
        for wizard in self:
            wizard.l10n_ve_is_purchase = len(wizard.move_ids) == 1 and wizard.move_ids.is_purchase_document()

    def _prepare_default_values(self, move):
        values = super()._prepare_default_values(move)
        if move.is_purchase_document() and move.company_id._l10n_ve_dmp_is_enabled():
            # Not the number of the original bill: the vendor's number, typed here or on the debit note
            values['ref'] = self.l10n_ve_partner_document_number if self.l10n_ve_is_purchase else False
        return values
