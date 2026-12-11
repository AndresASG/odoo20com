from odoo import api, models


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    @api.depends('line_ids')
    def _compute_actionable_errors(self):
        """Warn before paying an invoice whose withholding receipt is not emitted: the payment
        would settle the amount that should have been withheld."""
        super()._compute_actionable_errors()
        for wizard in self:
            pending = wizard.line_ids.move_id.filtered(
                lambda move: move.iva_retention_pending or move.islr_retention_pending
            )
            if pending:
                wizard.actionable_errors = {
                    **(wizard.actionable_errors or {}),
                    'pending_withholdings': {
                        'message': self.env._(
                            'Some invoices have a withholding pending (receipt not emitted or not registered yet): '
                            'process it before the payment so the withheld amount is not settled by it.'
                        ),
                        'action_text': self.env._('Check them'),
                        'action': pending._get_records_action(name=self.env._('Invoices pending withholding')),
                        'level': 'warning',
                    },
                }
