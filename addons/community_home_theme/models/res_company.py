import re

from odoo import fields, models

HOME_FONT_FAMILIES = [
    ("default", "Odoo Default"),
    ("system", "System UI"),
    ("segoe", "Segoe UI"),
    ("arial", "Arial / Helvetica"),
    ("roboto", "Roboto"),
    ("open_sans", "Open Sans"),
    ("lato", "Lato"),
    ("verdana", "Verdana"),
    ("georgia", "Georgia (serif)"),
]

HOME_FONT_WEIGHTS = [
    ("300", "Light"),
    ("400", "Normal"),
    ("500", "Medium"),
    ("600", "Semi-bold"),
    ("700", "Bold"),
]

# Font settings are stored as system parameters (one set per company) rather
# than as res.company columns, so updating the module files never requires a
# database upgrade before the server can start serving pages again.
HOME_FONT_DEFAULTS = {
    "home_font_family": "default",
    "home_font_size": 15,
    "home_font_weight": "400",
    "home_font_color": "#212529",
}

_COLOR_RE = re.compile(
    r"^(#[0-9a-fA-F]{3,8}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*(,\s*(0|1|0?\.\d+)\s*)?\))$"
)


def home_font_param_key(name, company_id):
    return f"community_home_theme.{name}.{company_id}"


class ResCompany(models.Model):
    _inherit = "res.company"

    home_background_image = fields.Binary(
        string="Home Screen Background",
        attachment=True,
    )

    def _get_home_font_values(self):
        """Raw stored font settings of this company, defaults filled in."""
        self.ensure_one()
        params = self.env["ir.config_parameter"].sudo()
        values = {}
        for name, default in HOME_FONT_DEFAULTS.items():
            key = home_font_param_key(name, self.id)
            if isinstance(default, int):
                values[name] = params.get_int(key, default)
            else:
                values[name] = params.get_str(key, default) or default
        return values

    def _set_home_font_values(self, values):
        self.ensure_one()
        params = self.env["ir.config_parameter"].sudo()
        for name, default in HOME_FONT_DEFAULTS.items():
            if name not in values:
                continue
            key = home_font_param_key(name, self.id)
            if isinstance(default, int):
                params.set_int(key, values[name])
            else:
                params.set_str(key, values[name])

    def _get_home_menu_style(self):
        """Safe, normalized style values for the home screen captions."""
        self.ensure_one()
        values = self._get_home_font_values()
        families = dict(HOME_FONT_FAMILIES)
        weights = dict(HOME_FONT_WEIGHTS)
        color = str(values["home_font_color"] or "").strip()
        if not _COLOR_RE.match(color):
            color = HOME_FONT_DEFAULTS["home_font_color"]
        family = values["home_font_family"]
        weight = str(values["home_font_weight"])
        return {
            "font_family": family if family in families else HOME_FONT_DEFAULTS["home_font_family"],
            "font_size": max(10, min(values["home_font_size"] or 15, 24)),
            "font_weight": weight if weight in weights else HOME_FONT_DEFAULTS["home_font_weight"],
            "font_color": color,
        }
