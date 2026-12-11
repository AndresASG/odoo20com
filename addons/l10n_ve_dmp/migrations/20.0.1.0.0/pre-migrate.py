"""Pre-migration of l10n_ve_dmp from Odoo 19.0 to Odoo 20.0.

Assumes the module is named ``l10n_ve_dmp`` in both 19.0 and 20.0.

What changed between 19.0 and 20.0 before Odoo 20 loads the updated models/data:
1. ``res.partner`` unified ``people_type_company`` and ``people_type_individual`` into
   ``islr_person_type`` (stored, user-editable) and removed the obsolete ``ppjnd`` option
   (which always used the ``PJDO`` tariff). We backfill ``islr_person_type`` from the old
   columns and map ``ppjnd`` -> ``pjdo`` before Odoo drops the two old columns.
2. ``l10n_latam_base`` was removed as a dependency in Odoo 20: Venezuelan identity cards
   (cédulas, v19 ``l10n_ve_dmp.it_ci``) and passports move from ``res_partner.vat`` into
   Odoo 20's ``res_partner.additional_identifiers`` JSONB column (``VE_CI`` / ``PASSPORT``),
   and RIFs (``it_rif``) are normalized without separators. Obsolete references to
   ``it_rif`` / ``it_ci`` are detached so cleanup cannot fail with a FK error.
3. Defensive rename of legacy municipal chart template XML IDs
   (``<cid>_ve_bios_account_1151007`` / ``2172005`` -> ``<cid>_ve_dmp_account_*``) if still
   present in ``ir_model_data`` so reloading the chart never duplicates municipal accounts.
4. Security rules moved from ``security/ir_rule.xml`` (``noupdate="1"``) and
   ``security/ir.model.access.csv`` into Odoo 20's unified ``security/ir.access.csv``.
"""
import logging
import re

from psycopg2.extras import execute_values

from odoo.tools.sql import column_exists, table_exists

_logger = logging.getLogger(__name__)

MODULE = 'l10n_ve_dmp'
VE_CI = 'VE_CI'
PASSPORT = 'PASSPORT'
VOID_IDENTIFIERS = ('', '/', 'na', 'NA', 'N/A')

IDENTIFICATION_SEPARATORS_RE = re.compile(r'[\s.\-]')
CEDULA_RE = re.compile(r'[VE][0-9]{4,8}')
RIF_RE = re.compile(r'[VEJGCP][0-9]{9}')


def _compact(value):
    return IDENTIFICATION_SEPARATORS_RE.sub('', value or '').upper()


def _normalize_cedula(value):
    number = _compact(value)
    if number.isdigit() and len(number) <= 8:
        number = 'V' + number
    return number if CEDULA_RE.fullmatch(number) else None


def _get_xmlid_res_id(cr, module, name):
    cr.execute(
        "SELECT res_id FROM ir_model_data WHERE module = %s AND name = %s",
        (module, name),
    )
    row = cr.fetchone()
    return row[0] if row else None


def _migrate_islr_person_type(cr):
    """Preserve every partner's ISLR condition in ``islr_person_type`` before ``people_type_company``
    and ``people_type_individual`` are dropped, and map removed ``ppjnd`` -> ``pjdo``."""
    if not column_exists(cr, 'res_partner', 'islr_person_type'):
        return

    has_company_col = column_exists(cr, 'res_partner', 'people_type_company')
    has_indiv_col = column_exists(cr, 'res_partner', 'people_type_individual')

    if has_company_col:
        cr.execute("""
            UPDATE res_partner
               SET islr_person_type = people_type_company
             WHERE COALESCE(islr_person_type, '') = ''
               AND is_company IS TRUE
               AND COALESCE(people_type_company, '') != ''
        """)
    if has_indiv_col:
        cr.execute("""
            UPDATE res_partner
               SET islr_person_type = people_type_individual
             WHERE COALESCE(islr_person_type, '') = ''
               AND COALESCE(is_company, FALSE) IS FALSE
               AND COALESCE(people_type_individual, '') != ''
        """)

    # v19 allowed 'ppjnd' (always used PJDO rate); v20 unifies it into 'pjdo'
    cr.execute("""
        UPDATE res_partner
           SET islr_person_type = 'pjdo'
         WHERE islr_person_type = 'ppjnd'
    """)
    ppjnd_count = cr.rowcount

    # Ensure commercial partners have a condition matching is_company (keeping residence)
    cr.execute("""
        UPDATE res_partner
           SET islr_person_type = CASE
               WHEN is_company IS TRUE THEN
                   CASE islr_person_type
                       WHEN 'pjdo' THEN 'pjdo'
                       WHEN 'pjnd' THEN 'pjnd'
                       WHEN 'pnnr' THEN 'pjnd'
                       ELSE 'pjdo'
                   END
               ELSE
                   CASE islr_person_type
                       WHEN 'pnre' THEN 'pnre'
                       WHEN 'pnnr' THEN 'pnnr'
                       WHEN 'pjnd' THEN 'pnnr'
                       ELSE 'pnre'
                   END
           END
         WHERE parent_id IS NULL
           AND (
               islr_person_type IS NULL
               OR (is_company IS TRUE AND islr_person_type NOT IN ('pjdo', 'pjnd'))
               OR (COALESCE(is_company, FALSE) IS FALSE AND islr_person_type NOT IN ('pnre', 'pnnr'))
           )
    """)
    normalized_count = cr.rowcount

    # Remove ir_default records pointing to the two dropped partner fields
    if table_exists(cr, 'ir_default') and table_exists(cr, 'ir_model_fields'):
        cr.execute("""
            DELETE FROM ir_default
             WHERE field_id IN (
                 SELECT id FROM ir_model_fields
                  WHERE model = 'res.partner'
                    AND name IN ('people_type_company', 'people_type_individual')
             )
        """)

    _logger.info(
        'l10n_ve_dmp 20.0 pre-migrate: islr_person_type unified (%s ppjnd -> pjdo, %s normalized).',
        ppjnd_count, normalized_count,
    )


def _migrate_latam_identification_types(cr):
    """Move v19 ``l10n_latam.identification.type`` Venezuelan cédulas (``it_ci``) and passports
    into Odoo 20 ``res_partner.additional_identifiers`` (``VE_CI`` / ``PASSPORT``) and normalize RIFs."""
    has_latam_col = column_exists(cr, 'res_partner', 'l10n_latam_identification_type_id')
    has_add_id_col = column_exists(cr, 'res_partner', 'additional_identifiers')

    it_ci_id = _get_xmlid_res_id(cr, MODULE, 'it_ci')
    it_rif_id = _get_xmlid_res_id(cr, MODULE, 'it_rif')
    it_pass_id = _get_xmlid_res_id(cr, 'l10n_latam_base', 'it_pass')
    it_vat_id = _get_xmlid_res_id(cr, 'l10n_latam_base', 'it_vat')
    ve_country_id = _get_xmlid_res_id(cr, 'base', 've')

    if has_latam_col and has_add_id_col:
        # 1. Cédulas (it_ci) -> additional_identifiers['VE_CI'], clearing vat on partner & child copies
        if it_ci_id:
            cr.execute("""
                SELECT id, vat
                  FROM res_partner
                 WHERE parent_id IS NULL
                   AND l10n_latam_identification_type_id = %s
                   AND COALESCE(vat, '') NOT IN %s
            """, (it_ci_id, VOID_IDENTIFIERS))
            cedulas = []
            rifs_under_ci = []
            for partner_id, vat in cr.fetchall():
                cedula = _normalize_cedula(vat)
                if cedula:
                    cedulas.append((partner_id, vat, cedula))
                else:
                    compacted = _compact(vat)
                    if RIF_RE.fullmatch(compacted) and compacted != vat:
                        rifs_under_ci.append((partner_id, vat, compacted))
            if cedulas:
                execute_values(cr, f"""
                    UPDATE res_partner p
                       SET vat = NULL,
                           additional_identifiers = CASE WHEN p.id = v.id
                               THEN COALESCE(p.additional_identifiers, '{{}}'::jsonb)
                                    || jsonb_build_object('{VE_CI}', v.number)
                               ELSE p.additional_identifiers END
                      FROM (VALUES %s) AS v(id, vat, number)
                     WHERE p.id = v.id OR (p.commercial_partner_id = v.id AND p.vat = v.vat)
                """, cedulas, page_size=1000)
            if rifs_under_ci:
                execute_values(cr, """
                    UPDATE res_partner p
                       SET vat = v.number
                      FROM (VALUES %s) AS v(id, vat, number)
                     WHERE p.id = v.id OR (p.commercial_partner_id = v.id AND p.vat = v.vat)
                """, rifs_under_ci, page_size=1000)
            _logger.info(
                'l10n_ve_dmp 20.0 pre-migrate: %s it_ci partners moved to %s (%s RIFs kept in vat).',
                len(cedulas), VE_CI, len(rifs_under_ci),
            )

        # 2. Venezuelan passports (l10n_latam_base.it_pass) -> additional_identifiers['PASSPORT']
        if it_pass_id and ve_country_id:
            cr.execute("""
                SELECT id, vat
                  FROM res_partner
                 WHERE parent_id IS NULL
                   AND country_id = %s
                   AND l10n_latam_identification_type_id = %s
                   AND COALESCE(vat, '') NOT IN %s
            """, (ve_country_id, it_pass_id, VOID_IDENTIFIERS))
            passports = []
            for partner_id, vat in cr.fetchall():
                compacted = _compact(vat)
                if compacted:
                    passports.append((partner_id, vat, compacted))
            if passports:
                execute_values(cr, f"""
                    UPDATE res_partner p
                       SET vat = NULL,
                           additional_identifiers = CASE WHEN p.id = v.id
                               THEN COALESCE(p.additional_identifiers, '{{}}'::jsonb)
                                    || jsonb_build_object('{PASSPORT}', v.number)
                               ELSE p.additional_identifiers END
                      FROM (VALUES %s) AS v(id, vat, number)
                     WHERE p.id = v.id OR (p.commercial_partner_id = v.id AND p.vat = v.vat)
                """, passports, page_size=1000)
                _logger.info(
                    'l10n_ve_dmp 20.0 pre-migrate: %s Venezuelan passports moved to %s.',
                    len(passports), PASSPORT,
                )

        # 3. RIFs (it_rif): normalize without separators
        if it_rif_id:
            cr.execute("""
                SELECT id, vat
                  FROM res_partner
                 WHERE parent_id IS NULL
                   AND l10n_latam_identification_type_id = %s
                   AND COALESCE(vat, '') NOT IN %s
            """, (it_rif_id, VOID_IDENTIFIERS))
            rifs = [
                (partner_id, vat, compacted)
                for partner_id, vat in cr.fetchall()
                if (compacted := _compact(vat)) and compacted != vat
            ]
            if rifs:
                execute_values(cr, """
                    UPDATE res_partner p
                       SET vat = v.number
                      FROM (VALUES %s) AS v(id, vat, number)
                     WHERE p.id = v.id OR (p.commercial_partner_id = v.id AND p.vat = v.vat)
                """, rifs, page_size=1000)

        # 4. Detach partner FKs from l10n_ve_dmp's it_rif/it_ci before Odoo deletes those XML records
        obsolete_ids = tuple(i for i in (it_rif_id, it_ci_id) if i)
        if obsolete_ids:
            cr.execute("""
                UPDATE res_partner
                   SET l10n_latam_identification_type_id = %s
                 WHERE l10n_latam_identification_type_id IN %s
            """, (it_vat_id, obsolete_ids))

    # If Odoo 20 removed l10n_latam_identification_type table altogether, clean stale ir_model_data
    if not table_exists(cr, 'l10n_latam_identification_type'):
        cr.execute("""
            DELETE FROM ir_model_data
             WHERE module = %s
               AND model = 'l10n_latam.identification.type'
               AND name IN ('it_rif', 'it_ci')
        """, (MODULE,))


def _migrate_chart_template_xmlids(cr):
    """If a database upgraded from 19 still carries ``<cid>_ve_bios_account_*`` XML IDs for the
    two municipal withholding accounts, rename them to ``<cid>_ve_dmp_account_*`` so chart reloads
    never create duplicate accounts."""
    for suffix in ('1151007', '2172005'):
        cr.execute("""
            UPDATE ir_model_data old
               SET name = regexp_replace(old.name, '_ve_bios_account_', '_ve_dmp_account_')
             WHERE old.module = 'account'
               AND old.model = 'account.account'
               AND old.name LIKE %s
               AND NOT EXISTS (
                   SELECT 1 FROM ir_model_data cur
                    WHERE cur.module = 'account'
                      AND cur.name = regexp_replace(old.name, '_ve_bios_account_', '_ve_dmp_account_')
               )
        """, (f'%_ve_bios_account_{suffix}',))
        if cr.rowcount:
            _logger.info(
                'l10n_ve_dmp 20.0 pre-migrate: renamed %s municipal account XML ID(s) (%s).',
                cr.rowcount, suffix,
            )


def _migrate_security_xmlids(cr):
    """Allow Odoo 20's ``security/ir.access.csv`` to update the 8 multi-company rules that were
    ``noupdate="1"`` in 19.0 ``security/ir_rule.xml``."""
    rule_names = (
        'account_retention_company_rule',
        'account_retention_line_company_rule',
        'account_ve_book_company_rule',
        'account_ve_book_line_company_rule',
        'account_ve_book_retention_company_rule',
        'account_ve_book_summary_company_rule',
        'account_wh_municipal_rates_company_rule',
        'account_wh_islr_employee_company_rule',
    )
    cr.execute("""
        UPDATE ir_model_data
           SET noupdate = FALSE
         WHERE module = %s
           AND name IN %s
           AND noupdate IS TRUE
    """, (MODULE, rule_names))


def migrate(cr, version):
    if not version:
        return
    _logger.info('Starting l10n_ve_dmp pre-migration from %s to 20.0.1.0.0.', version)
    _migrate_islr_person_type(cr)
    _migrate_latam_identification_types(cr)
    _migrate_chart_template_xmlids(cr)
    _migrate_security_xmlids(cr)
