import logging
from collections import Counter, defaultdict

from odoo.exceptions import UserError
from odoo.tools import SQL
from odoo.tools.sql import column_exists

from .models.account_tax_group import get_rate_class
from .models.chart_template import (
    RETENTION_ACCOUNTS, RETENTION_JOURNAL_FIELDS, SUPPLIER_WITHHOLDING_ACCOUNTS, VAT_TAX_GROUP_TYPES,
)
from .tools.partner_identifiers import RIF_RE, UNTYPED_CEDULA_RE, VE_CI, compact_identification, ve_ci_validate

_logger = logging.getLogger(__name__)

# IVA taxes of the 've' chart and the IVA classification of their tax group
TEMPLATE_TAX_TYPES = {
    'tax0sale': 'exempt',
    'tax0purchase': 'exempt',
    'tax1sale': 'additional',
    'tax1purchase': 'additional',
    'tax2sale': 'reduced',
    'tax2purchase': 'reduced',
    'tax3sale': 'general',
    'tax3purchase': 'general',
    'tax4sale': 'sdcf',
    'tax4purchase': 'sdcf',
}
# Classification of a tax that belongs in a tax group without classification (the books then classify it
# by its rate), e.g. a classification this database does not offer
UNCLASSIFIED = '_unclassified'

def _set_venezuela_currency(env):
    """Venezuela uses the bolívar VES since the 2018 reconversion, but Odoo's base data
    still gives the country the VEF and the chart template takes the company currency
    from the country. base.ve is a noupdate record, so it is written here, not in XML."""
    ves = env.ref('base.VES')
    ves.active = True
    env.ref('base.ve').currency_id = ves

def _set_company_currency_ves(env, company):
    """Move a Venezuelan company from VEF to VES when it has no accounting yet;
    with journal items the currency cannot change and must be migrated by hand."""
    ves = env.ref('base.VES')
    if company.currency_id == env.ref('base.VEF', raise_if_not_found=False) \
            and not company.root_id._existing_accounting():
        company.currency_id = ves

def _company_template_record(env, company, xmlid):
    return env.ref(f'account.{company.id}_{xmlid}', raise_if_not_found=False)

def _set_supplier_withholding_account_types(env, company):
    """The vendor withholding accounts are owed to the tax office: current liabilities, not the
    current assets of the l10n_ve chart. Accounts whose type was changed by hand are left alone."""
    for xmlid in SUPPLIER_WITHHOLDING_ACCOUNTS:
        account = _company_template_record(env, company, xmlid)
        if account and account.account_type == 'asset_current':
            account.account_type = 'liability_current'

# ----------------------------------------------------------------------
# IVA classification of the tax groups of existing databases
# ----------------------------------------------------------------------

def _get_template_record_ids(env, model, xmlids):
    """{record id: template xmlid} of the records of the chart of every company (account.<company id>_<xmlid>)."""
    company_ids = env['res.company'].sudo().with_context(active_test=False).search([]).ids
    names = [f'{company_id}_{xmlid}' for company_id in company_ids for xmlid in xmlids]
    records = env['ir.model.data'].sudo().search_fetch(
        [('module', '=', 'account'), ('model', '=', model), ('name', 'in', names)], ['name', 'res_id'],
    )
    return {record.res_id: record.name.split('_', 1)[1] for record in records}

def _classify_tax_groups(env, tax_types=None, general_rates=None):
    """Give the Venezuelan tax groups the IVA classification of their taxes, so that the books, the IVA
    withholdings and the tax report keep classifying each tax as before. Used by the install hook and by
    the 19.0.1.5.13 migration, which reads the classification the taxes had; running it again changes nothing.

    The taxes considered are the Venezuelan ones (tax or group of Venezuela) that are not withholding
    taxes nor groups of taxes, of every company and archived ones included: a tax group may hold the
    taxes of several companies, so each group is decided once, with all its taxes.

    The known classification of a tax is, in this order: ``tax_types`` (read by the migration from the
    removed tax fields), the classification of its xmlid of the 've' chart (TEMPLATE_TAX_TYPES), the
    classification its group already has. Otherwise it is unknown: the books took it as IVA by its rate.

    - The tax groups of the 've' chart keep the classification of the chart (VAT_TAX_GROUP_TYPES); the
      other groups take the one most of their taxes have (ties: the first tax by sequence), otherwise
      they keep theirs. A classification is never replaced by none, and a classification this database
      does not offer (a module was removed) is left alone with its taxes.
    - A tax of another classification moves to a copy of its group with it, "<group> (<classification>)",
      in the company of the tax. A tax of unknown classification stays when the class of its rate is the
      one of the group, otherwise it moves to a copy without classification, "<group> (Unclassified)".
      The copies are named in every installed language and reused when they already exist.
    - Taxes move with the ORM, one by one in a savepoint, journal items or not: the tax itself is updated
      (same tax, same history), and the tax group of its journal items, a stored related field, follows it
      (amounts untouched). When Point of Sale does not let a tax move (a session using it is open), the
      update stops with a message naming the tax: no tax is left in a group of another classification.

    :param tax_types: {account.tax id: classification or UNCLASSIFIED} of the taxes whose classification
        is known from outside (migration).
    :param general_rates: {res.company id: general IVA rate} to classify the taxes by their rate; for a
        company without one (nor a parent with one), its taxes classified as general rate give it.
    """
    tax_types = tax_types or {}
    general_rates = general_rates or {}
    cr = env.cr
    Group = env['account.tax.group'].with_context(active_test=False)
    Tax = env['account.tax'].with_context(active_test=False)
    tax_type_field = Group._fields['l10n_ve_tax_type']
    valid_types = set(tax_type_field.get_values(env))
    env.flush_all()

    # The withholding taxes of versions before 19.0.1.5.14 are not IVA: their column, unknown to the ORM, lasts
    # until that upgrade ends (read only)
    withholding_tax_ids = set()
    if column_exists(cr, 'account_tax', 'type_retention'):
        cr.execute(SQL("SELECT id FROM account_tax WHERE type_retention IS NOT NULL"))
        withholding_tax_ids = {tax_id for tax_id, in cr.fetchall()}
    venezuelan_taxes = Tax.search(
        [
            ('amount_type', '!=', 'group'),
            ('country_id', '!=', False),
            '|', ('country_id.code', '=', 'VE'), ('tax_group_id.country_id.code', '=', 'VE'),
        ],
        order='sequence, id',
    )
    taxes_by_group = defaultdict(list)
    for tax in venezuelan_taxes:
        if tax.id not in withholding_tax_ids:
            taxes_by_group[tax.tax_group_id.id].append((tax.id, tax.company_id.id, tax.amount or 0.0))
    template_group_types = {
        group_id: VAT_TAX_GROUP_TYPES[xmlid]
        for group_id, xmlid in _get_template_record_ids(env, 'account.tax.group', VAT_TAX_GROUP_TYPES).items()
    }
    template_tax_types = {
        tax_id: TEMPLATE_TAX_TYPES[xmlid]
        for tax_id, xmlid in _get_template_record_ids(env, 'account.tax', TEMPLATE_TAX_TYPES).items()
    }
    group_ids = set(taxes_by_group) | set(template_group_types)
    if not group_ids:
        return
    current_types = {group.id: group.l10n_ve_tax_type for group in Group.browse(sorted(group_ids)).exists()}

    company_rates = {}

    def get_general_rate(company_id):
        if company_id not in company_rates:
            company = env['res.company'].browse(company_id)
            company_rates[company_id] = next(
                (general_rates[parent.id] for parent in reversed(company.parent_ids) if parent.id in general_rates),
                None,
            ) or Tax._l10n_ve_get_general_rate(company)
        return company_rates[company_id]

    languages = ['en_US'] + [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    labels = {}

    def get_label(language, tax_type):
        if language not in labels:
            language_env = env(context=dict(env.context, lang=language))
            labels[language] = dict(tax_type_field._description_selection(language_env))
            labels[language][UNCLASSIFIED] = language_env._('Unclassified')
        return labels[language][tax_type or UNCLASSIFIED]

    venezuela = env.ref('base.ve')
    copies = {}

    def get_copy(group, tax_type, company_id):
        """Copy of ``group`` for the taxes of ``company_id`` classified ``tax_type`` (False: none)."""
        key = (group.id, tax_type, company_id)
        if key not in copies:
            names = {
                language: f'{group.with_context(lang=language).name} ({get_label(language, tax_type)})'
                for language in languages
            }
            country = group.country_id or venezuela
            split_group = Group.with_context(lang='en_US').search([
                ('company_id', '=', company_id),
                ('country_id', '=', country.id),
                ('l10n_ve_tax_type', '=', tax_type or False),
                ('name', '=', names['en_US']),
            ], limit=1)
            if not split_group:
                default = {
                    'name': names['en_US'],
                    'company_id': company_id,
                    'country_id': country.id,
                    'l10n_ve_tax_type': tax_type or False,
                }
                split_group = group.with_context(lang='en_US').copy(default)
                for language in languages[1:]:
                    split_group.with_context(lang=language).name = names[language]
                _logger.info(
                    'Tax group %s (id %s) created from %s (id %s).',
                    split_group.name, split_group.id, group.name, group.id,
                )
            copies[key] = split_group
        return copies[key]

    moves = defaultdict(list)
    type_writes = defaultdict(list)
    for group_id in sorted(group_ids):
        if group_id not in current_types:
            continue  # xmlid of a deleted group
        group = Group.browse(group_id)
        current = current_types[group_id] or False
        if current and current not in valid_types:
            _logger.warning(
                'Tax group %s (id %s) keeps its classification %r, which this database does not offer, '
                'and its taxes.', group.name, group_id, current,
            )
            continue
        members = []
        for tax_id, company_id, amount in taxes_by_group.get(group_id, []):
            if tax_id in tax_types:
                known = tax_types[tax_id]
            elif tax_id in template_tax_types:
                known = template_tax_types[tax_id]
            else:
                known = current or None
            if known and known != UNCLASSIFIED and known not in valid_types:
                _logger.warning(
                    'Tax %s (id %s): classification %r unknown to this database, the tax is left without one.',
                    Tax.browse(tax_id).name, tax_id, known,
                )
                known = UNCLASSIFIED
            members.append((tax_id, company_id, amount, known))
        votes = Counter(known for *_values, known in members if known and known != UNCLASSIFIED)
        group_type = template_group_types.get(group_id) or (max(votes, key=votes.get) if votes else False) or current

        for tax_id, company_id, amount, known in members:
            target = None  # stays
            if known == UNCLASSIFIED:
                if group_type:
                    target = False
            elif known:
                if known != group_type:
                    target = known
            elif group_type:
                if get_rate_class(amount, get_general_rate(company_id)) == group_type:
                    _logger.info(
                        'Tax %s (id %s), of unknown classification, stays in tax group %s (id %s) classified '
                        '%s: its rate has that IVA class.', Tax.browse(tax_id).name, tax_id, group.name,
                        group_id, group_type,
                    )
                else:
                    target = False
            if target is not None:
                moves[get_copy(group, target, company_id).id].append(tax_id)
        if group_type != current:
            type_writes[group_type].append(group_id)
            _logger.info(
                'Tax group %s (id %s) classified %s (it was %s).',
                group.name, group_id, group_type, current or 'not classified',
            )

    MovingTax = Tax.sudo()
    for new_group_id, tax_ids in moves.items():
        new_group = Group.browse(new_group_id)
        for tax in MovingTax.browse(tax_ids):
            try:
                with cr.savepoint():
                    tax.tax_group_id = new_group
                    tax.flush_recordset()
            except UserError as error:
                raise UserError(env._(
                    'The tax %(tax)s cannot move to the tax group %(group)s of its IVA classification: %(error)s\n'
                    'Close the Point of Sale sessions that use it and run the update again.',
                    tax=tax.name, group=new_group.name, error=error,
                )) from error
        _logger.info(
            'Taxes %s moved to tax group %s (id %s).',
            ', '.join(f'{tax.name} (id {tax.id})' for tax in Tax.browse(tax_ids)), new_group.name, new_group_id,
        )
    for group_type, group_ids_to_write in type_writes.items():
        Group.browse(group_ids_to_write).write({'l10n_ve_tax_type': group_type})
    env.flush_all()


# ----------------------------------------------------------------------
# Identifiers of the existing partners
# ----------------------------------------------------------------------

def _set_partner_identifiers(env):
    """Partners created before the installation keep the identity card in the tax id, where the core checks it as
    a RIF (it has no check digit). The identity card of a Venezuelan commercial partner moves to its identifier
    VE_CI (tools/partner_identifiers.py), the RIF is stored without separators, as res.partner._check_vat does.
    Written in SQL, without the checks of the core nor _check_unique_vat: a number that fails them is kept (and
    logged) and is checked the next time it is changed. The contacts of a person do not keep its identity card,
    as identifiers of persons are not copied to their contacts."""
    cr = env.cr
    venezuela = env.ref('base.ve', raise_if_not_found=False)
    if not venezuela:
        return
    env.flush_all()
    cr.execute(SQL("""
        SELECT id, vat FROM res_partner
         WHERE parent_id IS NULL AND country_id = %s AND COALESCE(vat, '') NOT IN ('', '/', 'na', 'NA', 'N/A')
    """, venezuela.id))
    identity_cards, rifs, invalid = [], [], []
    check_rif = env['res.partner'].check_vat_ve
    for partner_id, vat in cr.fetchall():
        number = compact_identification(vat)
        if UNTYPED_CEDULA_RE.fullmatch(number):
            identity_cards.append((partner_id, vat, ve_ci_validate(number)))
        elif RIF_RE.fullmatch(number) and check_rif(number):
            if number != vat:
                rifs.append((partner_id, vat, number))
        else:
            invalid.append(partner_id)
    if identity_cards:
        # The partner and its contacts and addresses, which had the number copied (vat is a commercial field):
        # the identity card goes on the partner only
        cr.execute_values(f"""
            UPDATE res_partner p
               SET vat = NULL,
                   additional_identifiers = CASE WHEN p.id = v.id
                       THEN COALESCE(p.additional_identifiers, '{{}}'::jsonb) || jsonb_build_object('{VE_CI}', v.number)
                       ELSE p.additional_identifiers END
              FROM (VALUES %s) AS v(id, vat, number)
             WHERE p.id = v.id OR (p.commercial_partner_id = v.id AND p.vat = v.vat)
        """, identity_cards, page_size=1000)
    if rifs:
        cr.execute_values("""
            UPDATE res_partner p
               SET vat = v.number
              FROM (VALUES %s) AS v(id, vat, number)
             WHERE p.id = v.id OR (p.commercial_partner_id = v.id AND p.vat = v.vat)
        """, rifs, page_size=1000)
    if identity_cards or rifs:
        env.invalidate_all()
        # is_company follows the RIF (res.partner._compute_is_company)
        partners = env['res.partner'].browse(sorted({row[0] for row in identity_cards + rifs}))
        env.add_to_compute(partners._fields['is_company'], partners)
        partners._recompute_recordset(['is_company'])
    _logger.info('Venezuelan partners: %s identity cards moved to %s, %s RIFs without separators.',
                 len(identity_cards), VE_CI, len(rifs))
    if invalid:
        _logger.warning(
            '%s Venezuelan partners keep a tax id that is neither a valid RIF nor an identity card; it is checked '
            'when it is changed. Partner ids: %s', len(invalid), invalid[:200])
    cr.execute("""
        SELECT vat, array_agg(id ORDER BY id)
          FROM res_partner
         WHERE id = commercial_partner_id AND COALESCE(vat, '') NOT IN ('', '/')
         GROUP BY vat HAVING count(*) > 1
    """)
    duplicates = cr.fetchall()
    if duplicates:
        _logger.warning(
            '%s numbers are shared by several commercial partners; the unique number check asks to change '
            'them when they are edited: %s', len(duplicates), duplicates[:50])


VE_STATE_CODES = (
    'AMA', 'ANZ', 'APU', 'ARA', 'BAR', 'BOL', 'CAR', 'COJ', 'DEA', 'DTC',
    'FAL', 'GUA', 'LAR', 'MER', 'MIR', 'MON', 'NVE', 'POR', 'SUC', 'TAC',
    'TRU', 'VAR', 'YAR', 'ZUL', 'DPF',
)


def pre_init_hook(env):
    """Bind any pre-existing Venezuelan states (created manually or left over from a previous
    localization) to ``l10n_ve_dmp.est_ve_<CODE>`` before ``data/res.country.state.xml`` loads,
    so the unique constraint ``res_country_state_name_code_uniq`` never fails on install."""
    venezuela = env.ref('base.ve', raise_if_not_found=False)
    if not venezuela:
        return
    existing = env['res.country.state'].sudo().search([
        ('country_id', '=', venezuela.id),
        ('code', 'in', VE_STATE_CODES),
    ])
    if not existing:
        return
    IrModelData = env['ir.model.data'].sudo()
    for state in existing:
        xmlid_name = f'est_ve_{state.code}'
        if not IrModelData.search([
            ('module', '=', 'l10n_ve_dmp'),
            ('name', '=', xmlid_name),
        ], limit=1):
            IrModelData.create({
                'module': 'l10n_ve_dmp',
                'name': xmlid_name,
                'model': 'res.country.state',
                'res_id': state.id,
            })
            _logger.info(
                'Bound existing Venezuelan state %s (%s, id %s) to l10n_ve_dmp.%s.',
                state.name, state.code, state.id, xmlid_name,
            )


def post_init_hook(env):
    """Align existing Venezuelan charts with the localization: IVA tax groups and taxes, withholding
    template, currency and the IVA classification of the tax groups."""
    _set_venezuela_currency(env)
    _set_partner_identifiers(env)
    # Branches share the chart of accounts and taxes of their root company:
    # loading the template on them again would duplicate the withholding accounts.
    companies = env['res.company'].search([('chart_template', '=', 've'), ('parent_id', '=', False)])
    for company in companies:
        # The tax groups and taxes of the localization: the existing ones updated in place (31 % and 16 %
        # instead of the 12 % and 22 % of l10n_ve, same taxes), the missing ones created (the two "Gravado"),
        # with the withholding accounts and journal, as when the package is loaded with the module installed
        env['account.chart.template']._l10n_ve_dmp_align_company(company)
        _set_supplier_withholding_account_types(env, company)
        _set_company_currency_ves(env, company)

    # The groups of the chart get its classification; taxes created by hand that their group would
    # misclassify (a 16% tax in VAT 0%) move to a group without one, which keeps classifying them by rate
    _classify_tax_groups(env)

    # The tax grids of the IVA return (data/account_tax_report_data.xml) go on the IVA taxes, and on the
    # journal items they have already made, so that periods booked before the installation are reported.
    # This runs last: the grids a tax gets follow the classification of its tax group.
    taxes = env['account.tax']._l10n_ve_get_taxes_for_iva_tags()
    taxes._l10n_ve_set_iva_tax_tags()
    taxes._l10n_ve_tag_iva_journal_items()
