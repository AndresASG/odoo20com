from odoo import api, fields, models

from .res_company import HOME_FONT_DEFAULTS, HOME_FONT_FAMILIES, HOME_FONT_WEIGHTS


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    home_background_image = fields.Binary(
        related="company_id.home_background_image",
        readonly=False,
    )

    # Not stored: values live in system parameters (see res.company), so no
    # database column is needed and file updates never require an upgrade.
    home_font_family = fields.Selection(
        selection=HOME_FONT_FAMILIES,
        string="Home Screen Font",
        compute="_compute_home_font",
        inverse="_inverse_home_font",
        readonly=False,
    )
    home_font_size = fields.Integer(
        string="Home Screen Font Size",
        compute="_compute_home_font",
        inverse="_inverse_home_font",
        readonly=False,
    )
    home_font_weight = fields.Selection(
        selection=HOME_FONT_WEIGHTS,
        string="Home Screen Font Weight",
        compute="_compute_home_font",
        inverse="_inverse_home_font",
        readonly=False,
    )
    home_font_color = fields.Char(
        string="Home Screen Font Color",
        compute="_compute_home_font",
        inverse="_inverse_home_font",
        readonly=False,
    )

    @api.depends("company_id")
    def _compute_home_font(self):
        for settings in self:
            company = settings.company_id or self.env.company
            settings.update(company._get_home_font_values())

    def _inverse_home_font(self):
        for settings in self:
            company = settings.company_id or self.env.company
            company._set_home_font_values({
                name: settings[name] or default
                for name, default in HOME_FONT_DEFAULTS.items()
            })

    def action_reset_home_font(self):
        self.ensure_one()
        (self.company_id or self.env.company)._set_home_font_values(HOME_FONT_DEFAULTS)
        return {"type": "ir.actions.client", "tag": "reload"}
