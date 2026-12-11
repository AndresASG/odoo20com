"""Post-migration of l10n_ve_dmp from Odoo 19.0 to Odoo 20.0.

Runs after Odoo 20 has loaded the updated models, unified ``security/ir.access.csv``,
``security/l10n_ve_dmp_security.xml`` (scope marker group), ``data/ir_cron_data.xml``,
views and data records:
1. Ensures Venezuela uses ``base.VES`` and aligns root Venezuelan companies.
2. Runs ``_set_partner_identifiers`` to move any remaining untyped Venezuelan cédulas
   (e.g. partners that had generic ``it_vat`` in 19.0) into ``additional_identifiers['VE_CI']``,
   normalize remaining RIFs and recompute ``is_company`` from the RIF.
3. Re-synchronizes ``res.partner.islr_person_type`` for any partner whose ``is_company``
   changed or that was left without a condition, keeping residence (PNRE <-> PJDO, PNNR <-> PJND).
4. Ensures tax group IVA classifications and IVA return tax grids are aligned (idempotent).
5. Ensures the technical view-scope group ``l10n_ve_dmp.group_l10n_ve_dmp_company`` has no users
   and that every company has ``retention_currency_id`` populated.
"""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.l10n_ve_dmp.hooks import (
    _classify_tax_groups,
    _set_company_currency_ves,
    _set_partner_identifiers,
    _set_supplier_withholding_account_types,
    _set_venezuela_currency,
)
from odoo.addons.l10n_ve_dmp.models.res_partner import (
    ISLR_COUNTERPART_TYPE,
    ISLR_DEFAULT_PERSON_TYPE,
    ISLR_PERSON_TYPES_OF,
)

_logger = logging.getLogger(__name__)


def _sync_partner_islr_person_type(env):
    """Fix any commercial partner whose ``islr_person_type`` is empty or no longer matches
    ``is_company`` after ``_set_partner_identifiers`` recomputed ``is_company`` from the RIF."""
    partners = env['res.partner'].with_context(active_test=False).search([
        ('parent_id', '=', False),
    ])
    to_fix = partners.filtered(
        lambda p: not p.islr_person_type or p.islr_person_type not in ISLR_PERSON_TYPES_OF[p.is_company]
    )
    for partner in to_fix:
        current = partner.islr_person_type
        new_val = ISLR_COUNTERPART_TYPE.get(current) or ISLR_DEFAULT_PERSON_TYPE[partner.is_company]
        partner.with_context(tracking_disable=True).write({'islr_person_type': new_val})
    if to_fix:
        _logger.info(
            'l10n_ve_dmp 20.0 post-migrate: synchronized islr_person_type on %s partner(s).',
            len(to_fix),
        )


def _sync_companies_and_taxes(env):
    _set_venezuela_currency(env)

    # Ensure every company (including branches) has retention_currency_id set
    missing_currency = env['res.company'].with_context(active_test=False).search([
        ('retention_currency_id', '=', False),
    ])
    for company in missing_currency:
        company.retention_currency_id = company.parent_id.retention_currency_id or company.currency_id

    ve_root_companies = env['res.company'].with_context(active_test=False).search([
        ('chart_template', '=', 've'),
        ('parent_id', '=', False),
    ])
    for company in ve_root_companies:
        _set_supplier_withholding_account_types(env, company)
        _set_company_currency_ves(env, company)

    _classify_tax_groups(env)

    taxes = env['account.tax']._l10n_ve_get_taxes_for_iva_tags()
    if taxes:
        taxes._l10n_ve_set_iva_tax_tags()


def _ensure_scope_marker_group_empty(env):
    """``group_l10n_ve_dmp_company`` is a technical view marker (models/l10n_ve_dmp_scope.py)
    and must never hold users directly."""
    marker = env.ref('l10n_ve_dmp.group_l10n_ve_dmp_company', raise_if_not_found=False)
    if marker and marker.user_ids:
        marker.user_ids = False


def migrate(cr, version):
    if not version:
        return
    _logger.info('Starting l10n_ve_dmp post-migration from %s to 20.0.1.0.0.', version)
    env = api.Environment(cr, SUPERUSER_ID, {})
    _set_partner_identifiers(env)
    _sync_partner_islr_person_type(env)
    _sync_companies_and_taxes(env)
    _ensure_scope_marker_group_empty(env)
    _logger.info('Finished l10n_ve_dmp post-migration to 20.0.1.0.0.')
