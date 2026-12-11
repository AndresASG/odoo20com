# -*- coding: utf-8 -*-
from odoo import models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # The localization settings are on the company form, one set per company (views/res_company_views.xml)
    def action_open_l10n_ve_company(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'res.company',
            'res_id': self.company_id.id,
            'views': [(False, 'form')],
            'target': 'current',
        }
