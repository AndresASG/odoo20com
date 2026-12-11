from odoo import _, fields, models
from odoo.exceptions import UserError


class AccountRetentionGenerateWizard(models.TransientModel):
    _name = 'account.retention.generate.wizard'
    _description = 'Generate Withholding Receipts'

    consolidated = fields.Boolean(
        string='Consolidated Withholdings',
        help='Create one receipt per withholding type for all selected invoices.',
    )
    generate_iva = fields.Boolean(string='IVA')
    generate_islr = fields.Boolean(string='ISLR')
    generate_municipal = fields.Boolean(string='Municipal')

    def action_generate(self):
        self.ensure_one()
        invoices = self.env['account.move'].browse(self.env.context.get('active_ids', [])).exists()
        retention_types = [
            retention_type for retention_type, enabled in (
                ('iva', self.generate_iva),
                ('islr', self.generate_islr),
                ('municipal', self.generate_municipal),
            ) if enabled
        ]
        if not invoices:
            raise UserError(_('Select at least one invoice.'))
        if not retention_types:
            raise UserError(_('Select at least one withholding type.'))
        retentions = self.env['account.retention']
        for retention_type in retention_types:
            retentions |= invoices._create_retentions(retention_type, self.consolidated)
        if len(retentions) == 1:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'account.retention',
                'res_id': retentions.id,
                'view_mode': 'form',
            }
        return {
            'type': 'ir.actions.act_window',
            'name': _('Withholding Receipts'),
            'res_model': 'account.retention',
            'view_mode': 'list,form',
            'domain': [('id', 'in', retentions.ids)],
        }
