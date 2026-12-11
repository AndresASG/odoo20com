from odoo import fields, models

# IVA classifications of a tax group: the books, the IVA withholdings and the tax report take its taxes as IVA
VAT_TYPES = ('exempt', 'sdcf', 'general', 'reduced', 'additional')
# IVA classifications without rate: exempt bases and bases without right to tax credit (SDCF)
ZERO_RATE_VAT_TYPES = ('exempt', 'sdcf')
# IVA classifications with a rate: a tax without rate in one of these groups is exempt
RATED_VAT_TYPES = ('general', 'reduced', 'additional')

# General IVA rate when the company has no tax classified as general rate
DEFAULT_GENERAL_RATE = 16.0

# ----------------------------------------------------------------------
# Tax grids of the IVA return
# ----------------------------------------------------------------------
# The grids (account.account.tag) that the IVA taxes carry on their repartition lines, by kind of tax use and
# IVA classification: the grid of the base repartition lines and the one of the tax repartition lines, the
# same on invoices and on refunds (credit notes subtract by the sign of their balance). The classifications
# without a rate only have a base grid.
#
# THIS IS THE ONLY PLACE WHERE THESE NAMES LIVE. Each one is the formula of exactly one tax_tags expression
# of data/account_tax_report_data.xml, where the sales ones carry a leading '-' so that they show positive,
# and tests/test_iva_tax_report.py checks that the report and this table say exactly the same thing. A grid
# is found by its name alone (expressions create their grids, so they have no xmlid), which is why renaming
# one here without renaming it in the XML aborts every chart load with the native missing-tag error.
#
# The names are Spanish, as the accountant reads them in the Tax Grids of a tax, and ASCII on purpose: the
# name of a grid is matched byte for byte against the formula of its expression, so an accent written NFC in
# one file and NFD in the other would silently break the whole localization.
IVA_TAX_TAGS = {
    'sale': {
        'exempt': {'base': 'Ventas exentas (base)'},
        'sdcf': {'base': 'Ventas SDCF (base)'},
        'general': {
            'base': 'Ventas alicuota general (base)',
            'tax': 'Ventas alicuota general (IVA)',
        },
        'reduced': {
            'base': 'Ventas alicuota reducida (base)',
            'tax': 'Ventas alicuota reducida (IVA)',
        },
        'additional': {
            'base': 'Ventas alicuota general mas adicional (base)',
            'tax': 'Ventas alicuota general mas adicional (IVA)',
        },
    },
    'purchase': {
        'exempt': {'base': 'Compras exentas (base)'},
        'sdcf': {'base': 'Compras SDCF (base)'},
        'general': {
            'base': 'Compras alicuota general (base)',
            'tax': 'Compras alicuota general (IVA)',
        },
        'reduced': {
            'base': 'Compras alicuota reducida (base)',
            'tax': 'Compras alicuota reducida (IVA)',
        },
        'additional': {
            'base': 'Compras alicuota general mas adicional (base)',
            'tax': 'Compras alicuota general mas adicional (IVA)',
        },
    },
}
# Grid of the IVA customers withhold from the company, which it deducts from its tax. It is on no tax: it goes on
# the withholding line of the entry of those receipts (account.retention), debit on invoices and credit on credit
# notes. The IVA the company withholds from its vendors is paid apart, so it is not in the IVA return.
IVA_WITHHELD_TAG = 'Retenciones de IVA soportadas'
# The 16 grid names, to tell our grids from the ones of other reports and of the user
IVA_TAX_TAG_NAMES = frozenset(
    name
    for classifications in IVA_TAX_TAGS.values()
    for grids in classifications.values()
    for name in grids.values()
)


def get_rate_class(amount, general_rate=DEFAULT_GENERAL_RATE):
    """IVA class of a rate against the general rate: the class of the taxes of a group without
    classification. Without rate, exempt."""
    if not amount:
        return 'exempt'
    if amount < general_rate:
        return 'reduced'
    if amount > general_rate:
        return 'additional'
    return 'general'


class AccountTaxGroup(models.Model):
    _inherit = 'account.tax.group'

    l10n_ve_tax_type = fields.Selection(
        selection=[
            ('exempt', 'Exempt'),
            ('sdcf', 'Without Tax Credit (SDCF)'),
            ('general', 'General Rate'),
            ('reduced', 'Reduced Rate'),
            ('additional', 'General + Additional Rate'),
            ('other', 'Not VAT'),
        ],
        string='Fiscal Classification',
        help='Venezuela: how the purchase and sales books, the IVA withholdings and the tax report treat the '
             'taxes of this group. Exempt and SDCF taxes are exempt whatever their rate; a tax without rate '
             'in a rated group is exempt too. Not VAT keeps the taxes out of the IVA (municipal taxes, for '
             'instance). The taxes of a group without classification count as IVA when the line has no '
             'classified one, by their rate against the general rate.',
    )

    def write(self, vals):
        """Reclassifying a group moves the tax grids of the IVA return of all its taxes with it: the grids
        follow the classification (account.tax._l10n_ve_get_iva_tag_names_by_tax), and nothing else would
        notice the change, as the taxes themselves are not written."""
        result = super().write(vals)
        if 'l10n_ve_tax_type' in vals and not self.env.context.get('l10n_ve_skip_iva_tag_sync'):
            taxes = self.env['account.tax'].with_context(active_test=False).search([
                ('tax_group_id', 'in', self.ids),
            ])
            # Only the journal items already posted are left alone: filling them in is a migration, or the
            # Backfill action of the taxes, not something a change of classification should do silently
            taxes._l10n_ve_set_iva_tax_tags()
        return result
