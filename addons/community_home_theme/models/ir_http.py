import logging

from odoo import models

_logger = logging.getLogger(__name__)


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        result = super().session_info()
        if not self.env.user._is_internal():
            return result
        allowed = result.get("user_companies", {}).get("allowed_companies", {})
        companies = self.env.user.company_ids.with_context(bin_size=True)
        for company in companies:
            entry = allowed.get(company.id) or allowed.get(str(company.id))
            if entry is None:
                continue
            entry["has_home_background"] = bool(company.home_background_image)
            try:
                entry["home_menu_style"] = company._get_home_menu_style()
            except Exception:  # never block the web client over cosmetics
                _logger.exception("Could not read home screen style of %s", company)
        return result
