from odoo import _, fields, models
from odoo.exceptions import UserError


class AccountRetentionCancelWizard(models.TransientModel):
    _name = 'account.retention.cancel.wizard'
    _description = 'Cancel Withholding Receipt Wizard'

    retention_id = fields.Many2one('account.retention', string='Withholding Receipt')
    reason = fields.Text(string='Reason for Cancellation', required=True)

    def action_confirm_cancel(self):
        self.ensure_one()
        retention_ids = self.retention_id or self.env['account.retention'].browse(
            self.env.context.get('active_ids', [])
        )
        if not retention_ids:
            raise UserError(_('No withholding receipt selected to cancel.'))
        for retention in retention_ids:
            if retention.state == 'emitted' and retention.move_id.state == 'posted':
                # Native reversal: unreconciles the invoice and reconciles the reversal with the entry
                retention.move_id._reverse_moves([{
                    'ref': _('Anulación de %s', retention._get_receipt_number()),
                    'date': fields.Date.context_today(self),
                }], cancel=True)
            retention.write({
                'cancellation_reason': self.reason,
                'state': 'cancel',
            })
            # Release the invoices so a new receipt can be generated for them
            retention_field = f'{retention.type_retention}_retention_id'
            retention.invoices_ids.filtered(
                lambda move: move[retention_field] == retention
            ).write({retention_field: False})
        return {'type': 'ir.actions.act_window_close'}
