import logging

from odoo import Command, models
from odoo.addons.account.models.chart_template import template
from odoo.exceptions import UserError
from odoo.tools import float_compare, html2plaintext

from .account_tax_group import IVA_TAX_TAGS
from .l10n_ve_dmp_scope import VE_CHART_TEMPLATE

_logger = logging.getLogger(__name__)

# Fields of a tax of the chart that are brought to the values of the localization on the existing tax itself
# (the tax keeps its id, its journal items and its history), instead of the native reload that renames it
# "[old] ..." and creates another one when its rate changed
TAX_FIELDS_UPDATED_IN_PLACE = ('name', 'description', 'invoice_label', 'amount', 'amount_type', 'tax_group_id')
TAX_FIELDS_TRANSLATED = ('name', 'description', 'invoice_label')

RETENTION_JOURNAL_FIELDS = (
    'journal_vat_purchase_id', 'journal_vat_sale_id',
    'journal_islr_purchase_id', 'journal_islr_sale_id',
    'journal_muni_purchase_id', 'journal_muni_sale_id',
)

# Withholding accounts of the company settings and the account of the chart each one starts with
RETENTION_ACCOUNTS = {
    'account_vat_purchase_id': 'account_activa_account_2172004',
    'account_vat_sale_id': 'account_activa_account_1151003',
    'account_islr_purchase_id': 'account_activa_account_2172002',
    'account_islr_sale_id': 'account_activa_account_1151002',
    'account_muni_purchase_id': 've_dmp_account_2172005',
    'account_muni_sale_id': 've_dmp_account_1151007',
}

# Vendor withholding accounts (IVA, ISLR) of the l10n_ve chart, which types them as current assets
SUPPLIER_WITHHOLDING_ACCOUNTS = ('account_activa_account_2172004', 'account_activa_account_2172002')

# IVA tax groups of the 've' chart and their IVA classification (account.tax.group.l10n_ve_tax_type)
VAT_TAX_GROUP_TYPES = {
    'tax_group_iva_0': 'exempt',
    'tax_group_iva_8': 'reduced',
    'tax_group_iva_16': 'general',
    'tax_group_iva_31': 'additional',
    'tax_group_iva_gra': 'sdcf',
}


class AccountChartTemplate(models.AbstractModel):
    _inherit = 'account.chart.template'

    @template(model='account.tax.group')
    def _get_account_tax_group(self, template_code):
        tax_groups = super()._get_account_tax_group(template_code)
        if template_code != 've':
            return tax_groups
        tax_groups.pop('tax_group_iva_12', None)
        tax_groups.pop('tax_group_iva_22', None)
        # Completed, not replaced: the groups of l10n_ve keep their country and their Spanish name (IVA 0%, IVA 8%)
        for xmlid, values in {
            'tax_group_iva_0': {'name': 'VAT 0%', 'name@es': 'IVA 0%', 'country_id': 'base.ve'},
            'tax_group_iva_8': {'name': 'VAT 8%', 'name@es': 'IVA 8%', 'country_id': 'base.ve'},
            'tax_group_iva_31': {'name': 'VAT 31%', 'name@es': 'IVA 31%', 'country_id': 'base.ve'},
            'tax_group_iva_16': {'name': 'VAT 16%', 'name@es': 'IVA 16%', 'country_id': 'base.ve'},
            'tax_group_iva_gra': {'name': 'Gravado', 'name@es': 'Gravado', 'country_id': 'base.ve'},
        }.items():
            tax_groups.setdefault(xmlid, {}).update(values)
        # The IVA classification of the taxes of the chart is the one of their tax group
        for xmlid, tax_type in VAT_TAX_GROUP_TYPES.items():
            tax_groups[xmlid]['l10n_ve_tax_type'] = tax_type
        return tax_groups

    @template(model='account.tax')
    def _get_account_tax(self, template_code):
        tax_data = super()._get_account_tax(template_code)
        if template_code != 've':
            return tax_data

        # The IVA classification of each tax is the one of its tax group (VAT_TAX_GROUP_TYPES)
        tax_updates = {
            'tax1sale': {
                'name': '31%',
                'description': 'VAT (31.0%) sales',
                'invoice_label': 'VAT (31.0%) sales',
                'description@es': 'IVA (31.0%) ventas',
                'invoice_label@es': 'IVA (31.0%) ventas',
                'amount': 31.0,
                'tax_group_id': 'tax_group_iva_31',
            },
            'tax1purchase': {
                'name': '31%',
                'description': 'VAT (31.0%) purchases',
                'invoice_label': 'VAT (31.0%) purchases',
                'description@es': 'IVA (31.0%) compras',
                'invoice_label@es': 'IVA (31.0%) compras',
                'amount': 31.0,
                'tax_group_id': 'tax_group_iva_31',
            },
            'tax3sale': {
                'name': '16%',
                'description': 'VAT (16.0%) sales',
                'invoice_label': 'VAT (16.0%) sales',
                'description@es': 'IVA (16.0%) ventas',
                'invoice_label@es': 'IVA (16.0%) ventas',
                'amount': 16.0,
                'tax_group_id': 'tax_group_iva_16',
            },
            'tax3purchase': {
                'name': '16%',
                'description': 'VAT (16.0%) purchases',
                'invoice_label': 'VAT (16.0%) purchases',
                'description@es': 'IVA (16.0%) compras',
                'invoice_label@es': 'IVA (16.0%) compras',
                'amount': 16.0,
                'tax_group_id': 'tax_group_iva_16',
            },
        }
        def zero_repartition_lines():
            return [
                Command.create({'repartition_type': 'base', 'document_type': 'invoice'}),
                Command.create({'repartition_type': 'tax', 'document_type': 'invoice'}),
                Command.create({'repartition_type': 'base', 'document_type': 'refund'}),
                Command.create({'repartition_type': 'tax', 'document_type': 'refund'}),
            ]
        tax_updates.update({
            'tax4sale': {
                'name': 'Gravado',
                'description': 'Gravado (sales)',
                'invoice_label': 'Gravado (sales)',
                'description@es': 'Gravado (ventas)',
                'invoice_label@es': 'Gravado (ventas)',
                'amount': 0.0,
                'amount_type': 'percent',
                'type_tax_use': 'sale',
                'tax_group_id': 'tax_group_iva_gra',
                'repartition_line_ids': zero_repartition_lines(),
            },
            'tax4purchase': {
                'name': 'Gravado',
                'description': 'Gravado (purchases)',
                'invoice_label': 'Gravado (purchases)',
                'description@es': 'Gravado (compras)',
                'invoice_label@es': 'Gravado (compras)',
                'amount': 0.0,
                'amount_type': 'percent',
                'type_tax_use': 'purchase',
                'tax_group_id': 'tax_group_iva_gra',
                'repartition_line_ids': zero_repartition_lines(),
            },
        })
        for xmlid, values in tax_updates.items():
            tax_data.setdefault(xmlid, {}).update(values)

        # Tax grids of the IVA return (data/account_tax_report_data.xml) on the base and tax repartition
        # lines of every IVA tax of the chart, invoices and refunds alike. Which grids a tax gets follows
        # from its tax group, the same rule the whole localization uses: the classification of the group
        # (VAT_TAX_GROUP_TYPES) plus the side it is used on. A tax of another group gets none.
        # A new company therefore starts out with the grids already in place, and so
        # does a company whose chart is reloaded later (_pre_reload_data keeps tag_ids).
        for values in tax_data.values():
            grids = IVA_TAX_TAGS.get(values.get('type_tax_use'), {}).get(
                VAT_TAX_GROUP_TYPES.get(values.get('tax_group_id')),
            )
            if not grids:
                continue
            for command in values.get('repartition_line_ids') or ():
                if not (isinstance(command, (list, tuple)) and len(command) == 3 and isinstance(command[2], dict)):
                    continue
                if grid := grids.get(command[2].get('repartition_type')):
                    command[2]['tag_ids'] = grid
        # Turns the names into ids, and raises the native error if the report data was not loaded
        self._deref_account_tags(template_code, tax_data)
        return tax_data

    # Retenciones: cuentas de retención (data/template/*-ve.csv)
    @template('ve', 'account.account')
    def _get_ve_dmp_account_account(self):
        accounts = self._parse_csv('ve', 'account.account', module='l10n_ve_dmp')
        # What the company withholds from its vendors is owed to the tax office: a liability
        accounts.update({xmlid: {'account_type': 'liability_current'} for xmlid in SUPPLIER_WITHHOLDING_ACCOUNTS})
        return accounts

    @template('ve', 'account.journal')
    def _get_ve_dmp_account_journal(self):
        return {
            've_retention': {
                'name': 'Withholdings',
                'name@es': 'Retenciones',
                'type': 'general',
                'code': 'RET',
                'show_on_dashboard': False,
            },
        }

    # ------------------------------------------------------------------
    # Taxes of an existing chart: updated, not replaced
    # ------------------------------------------------------------------

    def _pre_reload_data(self, company, template_data, data, force_create=True, force_update=False):
        """Reloading the Venezuelan package on a company that has it (the Fiscal Localization of the Accounting
        settings, the installation of the module): its taxes are first updated in place to the ones of the
        localization, so the native reload finds them unchanged and does not duplicate them.

        Not when ``force_update`` is set: Odoo then loads the template functions of a module just installed
        (account/models/ir_module.py), whose data holds only the few fields that module adds."""
        if company.chart_template == VE_CHART_TEMPLATE and data.get('account.tax') and not force_update:
            self._l10n_ve_dmp_update_taxes_in_place(company, data)
        return super()._pre_reload_data(company, template_data, data, force_create, force_update)

    def _l10n_ve_dmp_get_tax_group(self, xmlid, group_data):
        """Tax group of the chart of the company (self.env.company), created from the template when missing."""
        if not xmlid:
            return self.env['account.tax.group']
        group = self.ref(xmlid, raise_if_not_found=False)
        if not group and xmlid in group_data:
            group = self._load_data({'account.tax.group': {xmlid: dict(group_data[xmlid])}})['account.tax.group']
            _logger.info('Tax group %s (id %s) created from the Venezuelan chart.', group.name, group.id)
        return group

    def _l10n_ve_dmp_update_taxes_in_place(self, company, data):
        """Bring the existing taxes of the chart of ``company`` to the values of the localization (rate, name,
        labels, tax group), writing the tax itself: it keeps its id, its journal items and its history, and its
        tax group follows on its journal items (account.move.line.tax_group_id is related). Its Spanish labels
        follow too when they change.

        A tax the localization lacks is left for the native loading to create (the two "Gravado" taxes, for
        instance). A tax whose repartition lines differ from the template (added by hand) is kept as it is and
        left out of the reload, which would otherwise rename it "[old] ..." and create another one.

        Point of Sale does not let a tax used in an open session change its rate or its group: the update then
        stops with a message naming the tax, rather than leaving the taxes half updated."""
        self = self.with_company(company)  # noqa: PLW0642 self.ref() reads the chart of this company
        tax_data = data['account.tax']
        group_data = data.get('account.tax.group', {})
        # The installed languages, English first: where English is not active, Odoo keeps in en_US the value of the
        # language written last, so it is not compared on its own
        languages = sorted((code for code, _name in self.env['res.lang'].get_installed()), key=lambda code: code != 'en_US')
        for xmlid, values in list(tax_data.items()):
            tax = self.ref(xmlid, raise_if_not_found=False)
            if not tax:
                continue
            updates = {}
            for field_name in TAX_FIELDS_UPDATED_IN_PLACE:
                if field_name not in values or field_name in TAX_FIELDS_TRANSLATED:
                    continue
                value = values[field_name]
                if field_name == 'tax_group_id':
                    group = self._l10n_ve_dmp_get_tax_group(value, group_data)
                    if group and tax.tax_group_id != group:
                        updates[field_name] = group.id
                elif field_name == 'amount':
                    if float_compare(tax.amount, float(value or 0.0), precision_digits=4):
                        updates[field_name] = float(value or 0.0)
                elif tax[field_name] != value:
                    updates[field_name] = value
            # The labels in each installed language: the translation of the template (description@es for every
            # es_* language), or its value, as a new tax of the chart would have them
            translations = {}
            for field_name in TAX_FIELDS_TRANSLATED:
                if field_name not in values:
                    continue
                for code in languages:
                    expected = (code != 'en_US' and (
                        values.get(f'{field_name}@{code}') or values.get(f'{field_name}@{code.split("_")[0]}')
                    )) or values[field_name] or ''
                    current = tax.with_context(lang=code)[field_name] or ''
                    if tax._fields[field_name].type == 'html':
                        # The description is HTML (<p>VAT (16.0%) sales</p>): its text is compared
                        differs = html2plaintext(current).strip() != html2plaintext(expected).strip()
                    else:
                        differs = current != expected
                    if differs:
                        translations.setdefault(code, {})[field_name] = expected
            if not (updates or translations):
                continue
            try:
                with self.env.cr.savepoint():
                    if updates:
                        tax.write(updates)
                    for code, labels in translations.items():
                        tax.with_context(lang=code).write(labels)
            except UserError as error:
                raise UserError(self.env._(
                    'The tax %(tax)s of %(company)s cannot be updated to the Venezuelan localization: %(error)s',
                    tax=tax.name, company=company.display_name, error=error,
                )) from error
            _logger.info('Tax %s (id %s) of %s updated in place: %s %s.',
                         tax.name, tax.id, company.name, updates, translations)
            template_lines = [
                command for command in values.get('repartition_line_ids') or ()
                if isinstance(command, (list, tuple)) and command and command[0] != Command.CLEAR
            ]
            if template_lines and len(template_lines) != len(tax.repartition_line_ids):
                _logger.warning(
                    'Tax %s (id %s) of %s keeps its %s repartition lines (the localization has %s): it is not '
                    'reloaded, so that it is not replaced by another one.',
                    tax.name, tax.id, company.name, len(tax.repartition_line_ids), len(template_lines),
                )
                del tax_data[xmlid]

    def _post_load_data(self, template_code, company, template_data):
        super()._post_load_data(template_code, company, template_data)
        if template_code == VE_CHART_TEMPLATE:
            # The grids of the IVA return on every Venezuelan tax of the company, the ones kept out of the reload too
            taxes = self.env['account.tax'].with_context(active_test=False).search([
                *self.env['account.tax']._check_company_domain(company),
                ('country_id.code', '=', 'VE'),
            ])
            taxes._l10n_ve_set_iva_tax_tags()

    def _l10n_ve_dmp_align_company(self, company):
        """Load the Venezuelan localization on a company whose Venezuelan chart was loaded before the module was
        installed: its tax groups and taxes, updated in place and completed (the two "Gravado" taxes), and the
        withholding accounts and journal, set in its settings. Same steps as a reload of the package, limited to
        these records."""
        ChartTemplate = self.with_company(company).with_context(
            default_company_id=company.id,
            allowed_company_ids=[company.id],
            tracking_disable=True,
            lang='en_US',
            chart_template_load=True,
        )
        data = {
            'account.tax.group': ChartTemplate._get_chart_template_model_data(VE_CHART_TEMPLATE, 'account.tax.group'),
            'account.tax': ChartTemplate._get_chart_template_model_data(VE_CHART_TEMPLATE, 'account.tax'),
            # The withholding accounts of the module (the types of the l10n_ve ones: hooks.py)
            'account.account': ChartTemplate._parse_csv(VE_CHART_TEMPLATE, 'account.account', module='l10n_ve_dmp'),
            'account.journal': ChartTemplate._get_ve_dmp_account_journal(),
        }
        ChartTemplate._pre_reload_data(company, {}, data)
        ChartTemplate._load_data(data)
        ChartTemplate._load_translations(companies=company)

        journal = ChartTemplate.ref('ve_retention', raise_if_not_found=False)
        company_values = {
            field_name: journal.id for field_name in RETENTION_JOURNAL_FIELDS if journal and not company[field_name]
        }
        for field_name, xmlid in RETENTION_ACCOUNTS.items():
            account = ChartTemplate.ref(xmlid, raise_if_not_found=False)
            if account and not company[field_name]:
                company_values[field_name] = account.id
        if company_values:
            company.write(company_values)

    @template('ve', 'res.company')
    def _get_ve_dmp_res_company(self):
        # A branch without journals or accounts of its own follows its parent company: creating one loads this data
        # on it, and the ones of the chart would hide the ones the parent company has set
        if self.env.company.parent_id:
            return {}
        values = {field_name: 've_retention' for field_name in RETENTION_JOURNAL_FIELDS}
        values.update(RETENTION_ACCOUNTS)
        return {self.env.company.id: values}
