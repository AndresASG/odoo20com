import logging
from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import SQL

from .account_tax_group import (
    DEFAULT_GENERAL_RATE,
    IVA_TAX_TAG_NAMES,
    IVA_TAX_TAGS,
    RATED_VAT_TYPES,
    VAT_TYPES,
    ZERO_RATE_VAT_TYPES,
    get_rate_class,
)

_logger = logging.getLogger(__name__)

# Writing one of these on a tax can change the tax grids of the IVA return it has to carry: its
# classification comes from its tax group, which _compute_tax_group_id derives from the rate, and the grids
# themselves differ between sales and purchases. 'repartition_line_ids' is deliberately absent: editing the
# distribution of a tax by hand, Tax Grids included, must not be undone by this synchronization.
IVA_TAG_TRIGGER_FIELDS = frozenset({'amount', 'country_id', 'tax_group_id', 'type_tax_use', 'children_tax_ids'})

# Temporary tables of the journal item backfill (_l10n_ve_tag_iva_journal_items)
IVA_TAG_SCOPE_TABLE = 'l10n_ve_dmp_iva_tag_scope'
IVA_TAG_WANTED_TABLE = 'l10n_ve_dmp_iva_tag_wanted'


class AccountTax(models.Model):
    _inherit = 'account.tax'

    # The IVA classification of a tax is the one of its tax group
    l10n_ve_tax_type = fields.Selection(related='tax_group_id.l10n_ve_tax_type')

    # ------------------------------------------------------------------
    # IVA classification: the only rule, used by the books, the IVA withholdings and the tax report
    # ------------------------------------------------------------------

    @api.model
    def _l10n_ve_get_general_rate(self, company=None):
        """General IVA rate of a company (16 % by default): the rate of its first active tax classified
        as general rate, its parent companies' included."""
        company = company or self.env.company
        tax = self.with_context(active_test=True).search([
            *self._check_company_domain(company),
            ('amount_type', '=', 'percent'),
            ('amount', '!=', 0.0),
            ('tax_group_id.l10n_ve_tax_type', '=', 'general'),
        ], limit=1)
        return tax.amount or DEFAULT_GENERAL_RATE

    def _l10n_ve_get_iva_class(self, general_rate=None):
        """IVA class of the tax, from the classification of its tax group:

        - 'exempt' or 'sdcf' for a tax of an exempt or SDCF group, whatever its rate;
        - 'general', 'reduced' or 'additional' for a tax of a group of that class, 'exempt' without rate;
        - for a tax of a group without classification, the class of its rate against ``general_rate``
          (the general rate of its company when not given);
        - False when it is not IVA: groups 'Not VAT' or IGTF (any other classification) and groups of taxes
          (their children are classified instead).
        """
        self.ensure_one()
        if self.amount_type == 'group':
            return False
        tax_type = self.tax_group_id.l10n_ve_tax_type
        if tax_type in ZERO_RATE_VAT_TYPES:
            return tax_type
        if tax_type in RATED_VAT_TYPES:
            return tax_type if self.amount else 'exempt'
        if tax_type:
            return False
        if general_rate is None:
            general_rate = self._l10n_ve_get_general_rate(self.company_id)
        return get_rate_class(self.amount, general_rate)

    def _l10n_ve_get_iva_taxes(self):
        """IVA taxes among these taxes (the taxes of a line, groups of taxes flattened): the ones of a tax
        group classified as IVA. When there is none, the ones of a group without classification. Taxes of a
        group classified as another tax (Not VAT, IGTF) never are."""
        taxes = self.flatten_taxes_hierarchy()
        return taxes.filtered(lambda tax: tax.tax_group_id.l10n_ve_tax_type in VAT_TYPES) \
            or taxes.filtered(lambda tax: not tax.tax_group_id.l10n_ve_tax_type)

    def _l10n_ve_is_grouped_by_rate(self):
        """Venezuelan taxes whose tax group follows their rate when it is missing or contradicts it."""
        self.ensure_one()
        return (
            self.country_id.code == 'VE'
            and self.type_tax_use != 'none'
            and self.amount_type != 'group'
        )

    @api.depends('company_id', 'country_id', 'amount')
    def _compute_tax_group_id(self):
        """Venezuela: a new tax goes to the first group of the IVA class of its rate (VAT 16% for a 16% tax)
        instead of the first group of the country (VAT 0%, exempt). A tax also leaves a group whose IVA class
        contradicts its rate: an exempt or SDCF group with a rate, a rated group without one. Groups of
        another classification (Not VAT, IGTF), groups without classification and consistent choices are
        kept; the native rule applies when no group of the class exists."""
        Group = self.env['account.tax.group']
        regrouped = self.browse()
        general_rates = {}
        groups = {}
        for tax in self:
            if not tax._l10n_ve_is_grouped_by_rate():
                continue
            group = tax.tax_group_id
            group_type = group.l10n_ve_tax_type
            if group_type and group_type not in VAT_TYPES:
                continue
            misplaced = (
                not group
                or group.country_id != tax.country_id
                or group.company_id != tax.company_id
            )
            contradicts = (
                (group_type in ZERO_RATE_VAT_TYPES and tax.amount)
                or (group_type in RATED_VAT_TYPES and not tax.amount)
            )
            if not (misplaced or contradicts):
                continue
            company = tax.company_id
            if company not in general_rates:
                general_rates[company] = self._l10n_ve_get_general_rate(company)
            key = (company, tax.country_id, get_rate_class(tax.amount, general_rates[company]))
            if key not in groups:
                groups[key] = Group.search([
                    *Group._check_company_domain(company),
                    ('country_id', '=', tax.country_id.id),
                    ('l10n_ve_tax_type', '=', key[2]),
                ], limit=1)
            if groups[key]:
                tax.tax_group_id = groups[key]
                regrouped |= tax
        super(AccountTax, self - regrouped)._compute_tax_group_id()

    # ------------------------------------------------------------------
    # Tax grids of the IVA return (data/account_tax_report_data.xml)
    # ------------------------------------------------------------------

    @api.model
    def _l10n_ve_get_iva_tags(self):
        """{grid name: account.account.tag} of the 16 tax grids of the IVA return, the ones the tax_tags
        expressions of data/account_tax_report_data.xml create when they are loaded (IVA_TAX_TAGS).

        Empty, with a warning, when they are not all there: the grids of the taxes are then left alone
        instead of being half removed. Grids archived by hand come back; uninstalling the module archives
        nothing, as the native routine that would is @api.ondelete(at_uninstall=False)."""
        venezuela = self.env.ref('base.ve', raise_if_not_found=False)
        if not venezuela:
            return {}
        tags = self.env['account.account.tag'].with_context(active_test=False, lang='en_US').search([
            ('applicability', '=', 'taxes'),
            ('country_id', '=', venezuela.id),
            ('name', 'in', sorted(IVA_TAX_TAG_NAMES)),
        ])
        tags_by_name = {tag.name: tag for tag in tags}
        if missing := IVA_TAX_TAG_NAMES - set(tags_by_name):
            _logger.warning(
                'Tax grids of the IVA return missing (%s): the grids of the Venezuelan taxes are left as '
                'they are. Upgrade l10n_ve_dmp to create them again.', ', '.join(sorted(missing)),
            )
            return {}
        if archived := tags.filtered(lambda tag: not tag.active):
            archived.active = True
        return tags_by_name

    @api.model
    def _l10n_ve_get_taxes_for_iva_tags(self):
        """Every tax the grids of the IVA return belong on, or no longer belong on: the Venezuelan taxes
        (by their own country or the country of their group), of every company, archived ones included.

        Taxes that get no grid are part of it on purpose: the routines below then take the grids they
        should not have any more away from them."""
        return self.with_context(active_test=False).search([
            '|', ('country_id.code', '=', 'VE'), ('tax_group_id.country_id.code', '=', 'VE'),
        ])

    def _l10n_ve_get_iva_tax_uses(self):
        """{tax id: 'sale', 'purchase' or False}: which side of the IVA return each of these taxes belongs
        to. A tax that is only ever used inside groups of taxes ('none') follows the use of those groups,
        the way the books classify it once the group is flattened; one reached from both sides, or from
        none, gets no grid."""
        uses = {}
        children = self.browse()
        for tax in self:
            if tax.type_tax_use == 'none':
                children |= tax
            else:
                uses[tax.id] = tax.type_tax_use
        if children:
            parent_uses = defaultdict(set)
            parents = self.with_context(active_test=False).search([('children_tax_ids', 'in', children.ids)])
            for parent in parents:
                for child in parent.children_tax_ids:
                    parent_uses[child.id].add(parent.type_tax_use)
            for tax in children:
                found = parent_uses[tax.id] & set(IVA_TAX_TAGS)
                uses[tax.id] = found.pop() if len(found) == 1 else False
                if not uses[tax.id] and found:
                    _logger.info(
                        'Tax %s (id %s) is a child of groups of taxes used both on sales and on purchases: '
                        'no tax grid of the IVA return is set on it.', tax.name, tax.id,
                    )
        return uses

    def _l10n_ve_get_iva_tag_names_by_tax(self):
        """{tax id: {'base': grid name, 'tax': grid name}} for the taxes among these that carry grids of the
        IVA return: the Venezuelan IVA taxes used on sales or purchases, by the IVA classification of their
        tax group (_l10n_ve_get_iva_class, the one rule the books use too). Taxes that get no grid, among
        them the groups of taxes and the ones classified as another tax (Not VAT, IGTF), are left out of
        the result."""
        candidates = self.filtered(lambda tax: tax.country_id.code == 'VE')
        if not candidates:
            return {}
        uses = candidates._l10n_ve_get_iva_tax_uses()
        general_rates = {}

        def general_rate(company):
            if company not in general_rates:
                general_rates[company] = self._l10n_ve_get_general_rate(company)
            return general_rates[company]

        tag_names = {}
        for tax in candidates:
            type_tax_use = uses.get(tax.id)
            if type_tax_use not in IVA_TAX_TAGS:
                continue
            # Only a tax whose group has no classification is classified by its rate; the rate of a company
            # is looked up once, and not at all while a chart is being loaded, where every group has one
            rate = None if tax.tax_group_id.l10n_ve_tax_type else general_rate(tax.company_id)
            iva_class = tax._l10n_ve_get_iva_class(rate)
            if names := IVA_TAX_TAGS[type_tax_use].get(iva_class):
                tag_names[tax.id] = names
        return tag_names

    def _l10n_ve_set_iva_tax_tags(self):
        """Put the tax grids of the IVA return on the repartition lines of these taxes: the base grid of
        their classification on their base lines, its tax grid on their tax lines, on invoices and on
        refunds alike. The classifications without a rate (exempt, SDCF) get no tax grid, and neither do
        the reverse-charge lines, whose factor is negative, as native tagging leaves them out too.

        Grids of other reports and grids the user added are kept; grids of the IVA return that do not match
        the tax any more are taken away, so a tax that stops being IVA leaves the report. Returns the taxes
        whose grids changed.

        This writes on account.tax.repartition.line, not on account.tax: it therefore works on taxes that
        are already used and on archived ones, and Point of Sale (which forbids changing tax_group_id while
        a session is open) does not stand in the way."""
        # Checked before the grids are looked up, so that creating a tax outside Venezuela costs nothing
        # and does not warn about missing grids on a database that has no Venezuelan company
        venezuelan = self.filtered(
            lambda tax: 'VE' in (tax.country_id.code, tax.tax_group_id.country_id.code))
        if not venezuelan:
            return self.browse()
        tags_by_name = venezuelan._l10n_ve_get_iva_tags()
        if not tags_by_name:
            return self.browse()
        no_tag = self.env['account.account.tag']
        iva_tags = no_tag.union(tags_by_name.values())
        tag_names_by_tax = venezuelan._l10n_ve_get_iva_tag_names_by_tax()
        lines_by_target = defaultdict(lambda: self.env['account.tax.repartition.line'])
        changed = self.browse()
        for tax in venezuelan:
            names = tag_names_by_tax.get(tax.id) or {}
            for line in tax.repartition_line_ids:
                name = names.get(line.repartition_type)
                wanted = no_tag
                if name and (line.repartition_type == 'base' or line.factor_percent >= 0):
                    wanted = tags_by_name[name]
                target = (line.tag_ids - iva_tags) | wanted
                if target != line.tag_ids:
                    lines_by_target[tuple(sorted(target.ids))] |= line
                    changed |= tax
        for tag_ids, lines in lines_by_target.items():
            lines.tag_ids = [Command.set(list(tag_ids))]
        if changed:
            _logger.info(
                'Tax grids of the IVA return set on %s taxes: %s.',
                len(changed), ', '.join(f'{tax.name} (id {tax.id})' for tax in changed),
            )
        return changed

    def _l10n_ve_tag_iva_journal_items(self):
        """Give the journal items of these taxes the tax grids of the IVA return that their taxes carry now,
        the way the taxes themselves set them when the items were created: a tax item gets the grids of the
        repartition line that made it, a base item the base grids of its taxes. Grids of the IVA return that
        do not belong on an item any more are taken away first, so the routine can be run again after the
        taxes were reclassified without counting a base twice.

        Without this, the report is empty for the periods already declared, and for the open period when the
        upgrade happens in the middle of a month.

        Only the grids of the IVA return are touched, and only on items that a tax put there (items with a
        repartition line or with taxes); grids of other reports, and grids on items without any tax, are
        left alone. Taxes whose IVA is exigible on payment are skipped: natively their grids go on the cash
        basis entries, not here.

        Plain SQL on purpose:

        - tax_tag_ids is protected by the tax and fiscal lock dates (account_move_line.py
          _get_lock_date_protected_fields), and these items are posted and locked;
        - it is not part of the integrity hash of a journal item, and no stored field is computed from it,
          so nothing goes stale; only reporting data changes, no amount and no account.

        Groups of taxes are expanded one level through their children (account_tax_filiation_rel), as the
        base items of a group carry the group in tax_ids while native tagging uses the grids of the
        flattened children. A group whose children are groups themselves is not expanded further."""
        if not self:
            return
        tags_by_name = self._l10n_ve_get_iva_tags()
        if not tags_by_name:
            return
        cr = self.env.cr
        tax_ids = tuple(self.ids)
        tag_ids = tuple(tag.id for tag in tags_by_name.values())
        scope = SQL.identifier(IVA_TAG_SCOPE_TABLE)
        wanted = SQL.identifier(IVA_TAG_WANTED_TABLE)
        self.env.flush_all()

        # Temporary tables rather than one shared CTE: the same two sets are read by the log, the delete and
        # the insert. They are dropped first, so the routine can run twice in one transaction (and because a
        # connection of the pool may still carry them from an earlier one).
        self._l10n_ve_drop_iva_tag_tables()
        cr.execute(SQL('CREATE TEMPORARY TABLE %s (aml_id integer PRIMARY KEY)', scope))
        cr.execute(SQL(
            'CREATE TEMPORARY TABLE %s (aml_id integer NOT NULL, tag_id integer NOT NULL, '
            'PRIMARY KEY (aml_id, tag_id))', wanted,
        ))

        # The journal items whose grids of the IVA return we decide: the tax items and the base items of
        # these taxes, plus the items that still carry one of our grids although their tax no longer gives
        # it (a tax reclassified as Not VAT, for instance), so that those are cleaned up as well.
        cr.execute(SQL(
            """
            INSERT INTO %(scope)s (aml_id)
                 SELECT aml.id
                   FROM account_move_line aml
                  WHERE aml.tax_line_id IN %(tax_ids)s
                  UNION
                 SELECT line_tax.account_move_line_id
                   FROM account_move_line_account_tax_rel line_tax
                  WHERE line_tax.account_tax_id IN %(tax_ids)s
                     OR EXISTS (
                            SELECT 1
                              FROM account_tax_filiation_rel filiation
                             WHERE filiation.parent_tax = line_tax.account_tax_id
                               AND filiation.child_tax IN %(tax_ids)s
                        )
                  UNION
                 SELECT link.account_move_line_id
                   FROM account_account_tag_account_move_line_rel link
                   JOIN account_move_line aml ON aml.id = link.account_move_line_id
                  WHERE link.account_account_tag_id IN %(tag_ids)s
                    AND (
                        aml.tax_repartition_line_id IS NOT NULL
                        OR EXISTS (
                               SELECT 1
                                 FROM account_move_line_account_tax_rel line_tax
                                WHERE line_tax.account_move_line_id = aml.id
                           )
                    )
            """,
            scope=scope, tax_ids=tax_ids, tag_ids=tag_ids,
        ))

        # The grids of the IVA return each of them should carry, by the native rule (account_tax.py
        # _add_accounting_data_to_base_line_tax_details): the grids of its repartition line, and the base
        # grids of the taxes it carries. The second half also covers the base grids that native tagging
        # adds to the tax items of a tax whose base affects the taxes after it (include_base_amount).
        cr.execute(SQL(
            """
            INSERT INTO %(wanted)s (aml_id, tag_id)
                 SELECT scope.aml_id, rel.account_account_tag_id
                   FROM %(scope)s scope
                   JOIN account_move_line aml ON aml.id = scope.aml_id
                   JOIN account_move move ON move.id = aml.move_id
                   JOIN account_tax_repartition_line rep ON rep.id = aml.tax_repartition_line_id
                   JOIN account_tax tax ON tax.id = rep.tax_id
                   JOIN account_account_tag_account_tax_repartition_line_rel rel
                     ON rel.account_tax_repartition_line_id = rep.id
                  WHERE rel.account_account_tag_id IN %(tag_ids)s
                    AND (tax.tax_exigibility = 'on_invoice' OR move.always_tax_exigible
                         OR move.tax_cash_basis_origin_move_id IS NOT NULL)
                  UNION
                 SELECT scope.aml_id, rel.account_account_tag_id
                   FROM %(scope)s scope
                   JOIN account_move_line aml ON aml.id = scope.aml_id
                   JOIN account_move move ON move.id = aml.move_id
                   JOIN account_move_line_account_tax_rel line_tax
                     ON line_tax.account_move_line_id = scope.aml_id
              LEFT JOIN account_tax_filiation_rel filiation
                     ON filiation.parent_tax = line_tax.account_tax_id
                   JOIN account_tax tax
                     ON tax.id = COALESCE(filiation.child_tax, line_tax.account_tax_id)
                   JOIN account_tax_repartition_line rep
                     ON rep.tax_id = tax.id AND rep.repartition_type = 'base'
                   JOIN account_account_tag_account_tax_repartition_line_rel rel
                     ON rel.account_tax_repartition_line_id = rep.id
                  WHERE rel.account_account_tag_id IN %(tag_ids)s
                    AND (tax.tax_exigibility = 'on_invoice' OR move.always_tax_exigible
                         OR move.tax_cash_basis_origin_move_id IS NOT NULL)
            """,
            wanted=wanted, scope=scope, tag_ids=tag_ids,
        ))

        # What is about to change, per company, so that the accountant can see which periods the upgrade
        # touched: the grids of a period already declared change the figures of the report for it.
        cr.execute(SQL(
            """
            WITH changed AS (
                 SELECT wanted.aml_id
                   FROM %(wanted)s wanted
                  WHERE NOT EXISTS (
                            SELECT 1
                              FROM account_account_tag_account_move_line_rel link
                             WHERE link.account_move_line_id = wanted.aml_id
                               AND link.account_account_tag_id = wanted.tag_id
                        )
                  UNION
                 SELECT link.account_move_line_id
                   FROM account_account_tag_account_move_line_rel link
                   JOIN %(scope)s scope ON scope.aml_id = link.account_move_line_id
                  WHERE link.account_account_tag_id IN %(tag_ids)s
                    AND NOT EXISTS (
                            SELECT 1
                              FROM %(wanted)s wanted
                             WHERE wanted.aml_id = link.account_move_line_id
                               AND wanted.tag_id = link.account_account_tag_id
                        )
            )
            SELECT aml.company_id,
                   COUNT(*),
                   COUNT(*) FILTER (WHERE move.state = 'posted'),
                   MIN(aml.date),
                   MAX(aml.date)
              FROM changed
              JOIN account_move_line aml ON aml.id = changed.aml_id
              JOIN account_move move ON move.id = aml.move_id
          GROUP BY aml.company_id
            """,
            wanted=wanted, scope=scope, tag_ids=tag_ids,
        ))
        statistics = cr.fetchall()

        cr.execute(SQL(
            """
            DELETE FROM account_account_tag_account_move_line_rel AS link
                  USING %(scope)s scope
                  WHERE link.account_move_line_id = scope.aml_id
                    AND link.account_account_tag_id IN %(tag_ids)s
                    AND NOT EXISTS (
                            SELECT 1
                              FROM %(wanted)s wanted
                             WHERE wanted.aml_id = link.account_move_line_id
                               AND wanted.tag_id = link.account_account_tag_id
                        )
            """,
            scope=scope, wanted=wanted, tag_ids=tag_ids,
        ))
        removed = cr.rowcount
        cr.execute(SQL(
            """
            INSERT INTO account_account_tag_account_move_line_rel (account_move_line_id, account_account_tag_id)
                 SELECT wanted.aml_id, wanted.tag_id FROM %(wanted)s wanted
                     ON CONFLICT DO NOTHING
            """,
            wanted=wanted,
        ))
        added = cr.rowcount
        self._l10n_ve_drop_iva_tag_tables()
        self.env['account.move.line'].invalidate_model(['tax_tag_ids'])

        companies = self.env['res.company'].with_context(active_test=False)
        for company_id, items, posted, date_from, date_to in statistics:
            _logger.info(
                'Tax grids of the IVA return filled in on %s journal items (%s posted) of %s, from %s to %s.',
                items, posted, companies.browse(company_id).display_name, date_from, date_to,
            )
        if removed or added:
            _logger.info('Tax grids of the IVA return: %s removed, %s added.', removed, added)

    @api.model
    def _l10n_ve_drop_iva_tag_tables(self):
        for table in (IVA_TAG_SCOPE_TABLE, IVA_TAG_WANTED_TABLE):
            self.env.cr.execute(SQL('DROP TABLE IF EXISTS %s', SQL.identifier(table)))

    @api.model
    def action_l10n_ve_backfill_iva_tax_tags(self):
        """Set the tax grids of the IVA return on every Venezuelan IVA tax and fill them in on the journal
        items already booked. The upgrade to 19.0.1.5.13 does this once
        (migrations/19.0.1.5.13/end-20-iva_tax_tags.py); this is the way to do it again after taxes or tax
        groups were reclassified by hand, since a change of classification only moves the grids of the
        taxes, never those of history.

        Public (callable by RPC) and writing in SQL on every company: accounting administrators only."""
        if not self.env.su and not self.env.user.has_group('account.group_account_manager'):
            raise AccessError(self.env._('Only accounting administrators can fill in the tax grids of the IVA return.'))
        taxes = self._l10n_ve_get_taxes_for_iva_tags()
        taxes._l10n_ve_set_iva_tax_tags()
        taxes._l10n_ve_tag_iva_journal_items()

    # ------------------------------------------------------------------
    # Keeping the grids in step with the taxes
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        taxes = super().create(vals_list)
        # The default repartition lines are created by the computes of invoice_repartition_line_ids and
        # refund_repartition_line_ids, which run at the flush: they are run now, and repartition_line_ids, which
        # has the same inverse, is read again so that the cache sees the lines
        taxes.flush_recordset(['invoice_repartition_line_ids', 'refund_repartition_line_ids'])
        taxes.invalidate_recordset(['repartition_line_ids'])
        if not self.env.context.get('l10n_ve_skip_iva_tag_sync'):
            # The children of a new group of taxes too: on their own creation they had no parent yet, so
            # nothing told them which side of the IVA return they belong to
            (taxes | taxes.children_tax_ids)._l10n_ve_set_iva_tax_tags()
        return taxes

    def write(self, vals):
        """A tax whose rate, use, country or tax group changes belongs in other grids of the IVA return.
        The rate matters because _compute_tax_group_id moves the tax to the group of its IVA class, which
        happens inside that compute and not through a write of tax_group_id.

        The journal items already booked keep the grids they have: history is only filled in by the upgrade
        and by action_l10n_ve_backfill_iva_tax_tags, never silently."""
        # The children of a group of taxes follow the use of their parents, so they are synchronized with
        # it: the ones it had, which may be leaving, and the ones it has afterwards
        children = self.children_tax_ids if 'children_tax_ids' in vals else self.browse()
        result = super().write(vals)
        if not IVA_TAG_TRIGGER_FIELDS.isdisjoint(vals) and not self.env.context.get('l10n_ve_skip_iva_tag_sync'):
            (self | children | self.children_tax_ids)._l10n_ve_set_iva_tax_tags()
        return result
