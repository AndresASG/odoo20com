"""Scope of the Venezuelan localization: what it shows and does only exists for the companies whose Fiscal
Localization package (Accounting settings, res.company.chart_template) is Venezuela.

- Interface, by the company in use (the one of the company switcher), as if the module were not installed for the
  others:
    - view nodes marked with the technical group L10N_VE_DMP_GROUP are removed from the views (the view cache is
      kept per kind of company, as res.currency does for its labels). The group has no users: it is only a marker,
      and the marker is taken off for the Venezuelan companies, so the other groups of the node still apply;
    - the menus and the actions of the "Action" menu of the module are left out.
- Logic (constraints, computations, postings): by the company of each record (res.company._l10n_ve_dmp_is_enabled).
"""
from odoo import api, models

VE_CHART_TEMPLATE = 've'
# Technical group marking the view nodes of the localization (security/l10n_ve_dmp_security.xml)
L10N_VE_DMP_GROUP = 'l10n_ve_dmp.group_l10n_ve_dmp_company'
# Menus and actions of the localization and of its extensions (l10n_ve_dmp_igtf, ...)
L10N_VE_DMP_MODULE_PREFIX = 'l10n_ve_dmp'


def l10n_ve_dmp_active(env):
    """Whether the company in use has the Venezuelan Fiscal Localization package."""
    return env.company._l10n_ve_dmp_is_enabled()


def _remove_node(node):
    """Remove an element of an arch, keeping the text that follows it."""
    parent = node.getparent()
    if parent is None:
        return
    if node.tail:
        previous = node.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or '') + node.tail
        else:
            parent.text = (parent.text or '') + node.tail
    parent.remove(node)


def apply_l10n_ve_dmp_scope(arch, enabled):
    """Remove the nodes of the localization from ``arch`` when the company in use is not Venezuelan, otherwise
    take the marker off them (their other groups, if any, are then checked as usual)."""
    for node in arch.xpath('//*[@groups]'):
        groups = [group.strip() for group in node.get('groups').split(',')]
        if L10N_VE_DMP_GROUP not in groups:
            continue
        if not enabled:
            _remove_node(node)
            continue
        others = [group for group in groups if group != L10N_VE_DMP_GROUP]
        if others:
            node.set('groups', ','.join(others))
        else:
            del node.attrib['groups']
    return arch


class Base(models.AbstractModel):
    _inherit = 'base'

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return key + (('l10n_ve_dmp', l10n_ve_dmp_active(self.env)),)

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        apply_l10n_ve_dmp_scope(arch, l10n_ve_dmp_active(self.env))
        return arch, view


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    def load_web_menus(self, debug):
        """Without the Venezuelan package in the company in use, the menus of the localization are left out (and
        the menus under them). The menus are cached by user, not by company: they are filtered here, after."""
        menus = super().load_web_menus(debug)
        if l10n_ve_dmp_active(self.env):
            return menus
        hidden = {
            menu_id for menu_id, menu in menus.items()
            if (menu.get('xmlid') or '').split('.', 1)[0].startswith(L10N_VE_DMP_MODULE_PREFIX)
        }
        if not hidden:
            return menus
        # The menus under a hidden one go with it
        pending = list(hidden)
        while pending:
            for child_id in menus.get(pending.pop(), {}).get('children', ()):
                if child_id not in hidden:
                    hidden.add(child_id)
                    pending.append(child_id)
        return {
            menu_id: dict(menu, children=[child for child in menu['children'] if child not in hidden])
            for menu_id, menu in menus.items()
            if menu_id not in hidden
        }


class IrActionsActions(models.Model):
    _inherit = 'ir.actions.actions'

    def get_bindings(self, model_name):
        """The actions of the localization in the "Action" and "Print" menus only for the Venezuelan companies."""
        bindings = super().get_bindings(model_name)
        if not bindings or l10n_ve_dmp_active(self.env):
            return bindings
        action_ids = set(self.env['ir.model.data'].sudo().search([
            ('module', '=like', f'{L10N_VE_DMP_MODULE_PREFIX}%'),
            ('model', '=like', 'ir.actions.%'),
        ]).mapped('res_id'))
        if not action_ids:
            return bindings
        result = {}
        for binding_type, actions in bindings.items():
            kept = [action for action in actions if action.get('id') not in action_ids]
            if kept:
                result[binding_type] = kept
        return result
