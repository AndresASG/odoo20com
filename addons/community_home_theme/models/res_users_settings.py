from odoo import fields, models


class ResUsersSettings(models.Model):
    _inherit = "res.users.settings"

    homemenu_config = fields.Json(
        string="Home Menu App Order",
        readonly=True,
        help="Order of the apps on the home screen, as a list of menu XML ids.",
    )
