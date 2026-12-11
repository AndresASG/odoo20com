from odoo import models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    def _register_hook(self):
        """Keep the withholdings menu under Accounting > Accounting (account.menu_finance_entries),
        next to the journal entries. Enterprise moves the accounting menus under its own Accounting app
        and hides account.menu_finance, so the menu follows the entries menu rather than the app."""
        super()._register_hook()
        menu = self.env.ref('l10n_ve_dmp.menu_account_retention_root', raise_if_not_found=False)
        entries_menu = self.env.ref('account.menu_finance_entries', raise_if_not_found=False)
        if menu and entries_menu and menu.parent_id != entries_menu:
            menu.sudo().parent_id = entries_menu
