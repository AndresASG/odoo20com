import ast

from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.l10n_ve_dmp.hooks import TEMPLATE_TAX_TYPES
from odoo.addons.l10n_ve_dmp.models.account_tax_group import IVA_TAX_TAG_NAMES, IVA_TAX_TAGS, IVA_WITHHELD_TAG


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestIvaTaxReport(AccountTestInvoicingCommon):
    """Tax grids of the IVA return (data/account_tax_report_data.xml) on the taxes and the journal items."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.chart = cls.env['account.chart.template'].with_company(cls.company)
        cls.report = cls.env.ref('l10n_ve_dmp.tax_report_ve')

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _names(self, tags):
        """The grid names as they are stored, which is how the report and IVA_TAX_TAGS spell them."""
        return set(tags.with_context(lang='en_US').mapped('name'))

    def _template_tax(self, xmlid):
        return self.chart.ref(xmlid)

    def _group(self, name, tax_type):
        return self.env['account.tax.group'].create({
            'name': name,
            'l10n_ve_tax_type': tax_type,
            'country_id': self.env.ref('base.ve').id,
        })

    def _tax(self, name, amount, group, type_tax_use='sale'):
        return self.env['account.tax'].create({
            'name': name,
            'amount': amount,
            'amount_type': 'percent',
            'type_tax_use': type_tax_use,
            'tax_group_id': group.id,
        })

    def _invoice(self, move_type, tax):
        return self._create_invoice(move_type=move_type, post=True, invoice_line_ids=[Command.create({
            'product_id': self.product_a.id,
            'quantity': 1,
            'price_unit': 100.0,
            'tax_ids': [Command.set(tax.ids)],
        })])

    def _base_grids(self, invoice):
        return self._names(invoice.invoice_line_ids.tax_tag_ids)

    def _tax_grids(self, invoice):
        return self._names(invoice.line_ids.filtered('tax_line_id').tax_tag_ids)

    # ------------------------------------------------------------------
    # The report and the single list of grid names
    # ------------------------------------------------------------------

    def test_report_grids_are_the_ones_of_the_taxes(self):
        """Every tax_tags expression of the report is one of the 16 names of IVA_TAX_TAGS or the grid of the
        withheld IVA, and each name is used exactly once: that is what makes the grids the taxes carry the
        grids the report reads."""
        expressions = self.report.line_ids.expression_ids
        tag_expressions = expressions.filtered(lambda expression: expression.engine == 'tax_tags')
        formulas = [expression.formula.lstrip('-') for expression in tag_expressions]
        self.assertEqual(set(formulas), set(IVA_TAX_TAG_NAMES) | {IVA_WITHHELD_TAG})
        self.assertEqual(len(formulas), len(set(formulas)), 'a grid is read by more than one expression')
        # Sales are credits in the accounts and have to be negated to show positive; purchases are not
        for expression in tag_expressions:
            sales = expression.formula.lstrip('-').startswith('Ventas')
            self.assertEqual(expression.formula.startswith('-'), sales, expression.formula)

    def test_report_domains_only_quote_known_grids(self):
        """The import and export rows find the grids by name. They must quote names that exist, and their
        domains must be domains account.move.line really accepts."""
        domain_expressions = self.report.line_ids.expression_ids.filtered(
            lambda expression: expression.engine == 'domain')
        self.assertTrue(domain_expressions)
        for expression in domain_expressions:
            domain = ast.literal_eval(expression.formula)
            # Runs the SQL: a domain the report could not compute fails here
            self.env['account.move.line'].search_count(domain)
            quoted = set()
            for term in domain:
                if isinstance(term, (list, tuple)) and term[0] == 'tax_tag_ids':
                    for sub_term in term[2]:
                        if isinstance(sub_term, (list, tuple)) and sub_term[0] == 'name':
                            value = sub_term[2]
                            quoted |= {value} if isinstance(value, str) else set(value)
            self.assertTrue(quoted, expression.report_line_name)
            self.assertLessEqual(quoted, set(IVA_TAX_TAG_NAMES), expression.report_line_name)

    # ------------------------------------------------------------------
    # The taxes of the chart
    # ------------------------------------------------------------------

    def test_chart_taxes_carry_their_grids(self):
        """The 10 IVA taxes of the chart carry the grids of their classification on both document types:
        the base grid on the base lines, the tax grid on the tax lines, none where the class has no rate."""
        for xmlid, iva_class in TEMPLATE_TAX_TYPES.items():
            tax = self._template_tax(xmlid)
            self.assertTrue(tax, xmlid)
            grids = IVA_TAX_TAGS[tax.type_tax_use][iva_class]
            for line in tax.repartition_line_ids:
                expected = {grids[line.repartition_type]} if line.repartition_type in grids else set()
                self.assertEqual(
                    self._names(line.tag_ids), expected,
                    f'{xmlid} {line.document_type} {line.repartition_type}',
                )

    # ------------------------------------------------------------------
    # Journal items
    # ------------------------------------------------------------------

    def test_invoice_items_get_the_grids(self):
        invoice = self._invoice('out_invoice', self._template_tax('tax3sale'))
        self.assertEqual(self._base_grids(invoice), {IVA_TAX_TAGS['sale']['general']['base']})
        self.assertEqual(self._tax_grids(invoice), {IVA_TAX_TAGS['sale']['general']['tax']})

    def test_exempt_items_get_only_a_base_grid(self):
        invoice = self._invoice('out_invoice', self._template_tax('tax0sale'))
        self.assertEqual(self._base_grids(invoice), {IVA_TAX_TAGS['sale']['exempt']['base']})
        self.assertFalse(self._tax_grids(invoice))

    def test_backfill_fills_in_items_already_booked(self):
        """What the upgrade does for history: the items of a tax get the grids the tax carries now."""
        tax = self._template_tax('tax3purchase')
        bill = self._invoice('in_invoice', tax)
        self.env.flush_all()
        self.env.cr.execute(
            'DELETE FROM account_account_tag_account_move_line_rel WHERE account_move_line_id IN %s',
            [tuple(bill.line_ids.ids)],
        )
        self.env['account.move.line'].invalidate_model(['tax_tag_ids'])
        self.assertFalse(self._base_grids(bill))

        tax._l10n_ve_tag_iva_journal_items()
        self.assertEqual(self._base_grids(bill), {IVA_TAX_TAGS['purchase']['general']['base']})
        self.assertEqual(self._tax_grids(bill), {IVA_TAX_TAGS['purchase']['general']['tax']})

    def test_backfill_runs_twice_without_doubling(self):
        tax = self._template_tax('tax3sale')
        invoice = self._invoice('out_invoice', tax)
        tax._l10n_ve_tag_iva_journal_items()
        tax._l10n_ve_tag_iva_journal_items()
        self.assertEqual(self._base_grids(invoice), {IVA_TAX_TAGS['sale']['general']['base']})

    # ------------------------------------------------------------------
    # The grids follow the classification
    # ------------------------------------------------------------------

    def test_new_tax_gets_the_grids_of_its_group(self):
        tax = self._tax('IVA 8 test', 8.0, self._group('Reducida test', 'reduced'))
        base_line = tax.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'base')
        tax_line = tax.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax')
        self.assertEqual(self._names(base_line.tag_ids), {IVA_TAX_TAGS['sale']['reduced']['base']})
        self.assertEqual(self._names(tax_line.tag_ids), {IVA_TAX_TAGS['sale']['reduced']['tax']})

    def test_grids_follow_the_side_the_tax_is_used_on(self):
        tax = self._tax('IVA 16 test', 16.0, self._group('General test', 'general'))
        self.assertEqual(
            self._names(tax.repartition_line_ids.tag_ids),
            {IVA_TAX_TAGS['sale']['general']['base'], IVA_TAX_TAGS['sale']['general']['tax']},
        )
        tax.type_tax_use = 'purchase'
        self.assertEqual(
            self._names(tax.repartition_line_ids.tag_ids),
            {IVA_TAX_TAGS['purchase']['general']['base'], IVA_TAX_TAGS['purchase']['general']['tax']},
        )

    def test_grids_follow_a_reclassified_group(self):
        group = self._group('Mixta test', 'general')
        tax = self._tax('IVA 16 reclass test', 16.0, group)
        group.l10n_ve_tax_type = 'reduced'
        self.assertEqual(
            self._names(tax.repartition_line_ids.tag_ids),
            {IVA_TAX_TAGS['sale']['reduced']['base'], IVA_TAX_TAGS['sale']['reduced']['tax']},
        )

    def test_a_tax_that_stops_being_iva_leaves_the_report(self):
        """A tax moved to a group classified as another tax loses its grids, and the backfill takes them
        away from the items it had already made: the report must not keep counting it."""
        tax = self._tax('IVA 16 leaving test', 16.0, self._group('General leaving test', 'general'))
        invoice = self._invoice('out_invoice', tax)
        self.assertEqual(self._base_grids(invoice), {IVA_TAX_TAGS['sale']['general']['base']})

        tax.tax_group_id = self._group('Municipal test', 'other')
        self.assertFalse(self._names(tax.repartition_line_ids.tag_ids) & set(IVA_TAX_TAG_NAMES))
        tax._l10n_ve_tag_iva_journal_items()
        self.assertFalse(self._base_grids(invoice) & set(IVA_TAX_TAG_NAMES))
        self.assertFalse(self._tax_grids(invoice) & set(IVA_TAX_TAG_NAMES))
