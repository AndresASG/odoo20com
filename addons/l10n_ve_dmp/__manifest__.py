{
    'name': 'Venezuela - Localización',
    'version': '20.0.1.0.0',
    'category': 'Accounting/Localizations',
    'summary': 'Localización fiscal completa para Venezuela (IVA, ISLR, Municipal, Libros Fiscales y Archivos SENIAT)',
    'description': """
Localización Fiscal Completa para Venezuela (Odoo 20)
=====================================================
* Retenciones de IVA (75% y 100%) bajo Providencia SNAT/2025/000054, comprobantes PDF, envío por correo y archivo TXT quincenal SENIAT.
* Retenciones de ISLR bajo Decreto 1.808 (PNRE, PNNR, PJDO, PJND), Tarifa N° 2 acumulada, retenciones de sueldos (concepto 001) y archivo XML mensual SENIAT.
* Retenciones Municipales configurables por compañía y catálogo completo de Estados, Municipios y Parroquias de Venezuela.
* Libros Fiscales de Compras y Ventas en PDF oficial y Excel (.xlsx), con consolidación y detalle por sucursal.
* Control automático de Número de Control en diarios de ventas, Notas de Crédito/Débito, validación de RIF/Cédula (VE_CI) y declaración de IVA.
* Soporte completo multi-compañía y sucursales con aislamiento fiscal automático.
    """,
    'author': 'Andres D. - Eduardo P. - Francisco M.',
    'license': 'OPL-1',
    'countries': ['ve'],
    'depends': [
        'base_address_extended', 'l10n_ve', 'contacts', 'account', 'account_debit_note',
        'sale', 'purchase', 'stock', 'product', 'mail', 'portal',
    ],
    'data': [
        'security/l10n_ve_dmp_security.xml',
        'data/account_tax_report_data.xml',
        'data/res.country.state.xml',
        'data/res.country.state.municipality.xml',
        'data/res.country.state.municipality.parish.xml',
        'data/account_wh_islr_concept_data.xml',
        'data/account_wh_islr_rates_data.xml',
        'data/account_wh_islr_bracket_data.xml',
        'data/account_wh_ut_data.xml',
        'data/res_partner_data.xml',
        'report/ve_book_report.xml',
        'report/account_retention_report.xml',
        'data/mail_template_data.xml',
        'data/ir_cron_data.xml',
        'views/res_config_settings.xml',
        'views/res_company_views.xml',
        'views/res_partner_views.xml',
        'views/account_move_views.xml',
        'views/account_journal_views.xml',
        'views/filter_partner_views.xml',
        'views/account_retention_views.xml',
        'views/account_wh_islr_employee_views.xml',
        'wizard/account_retention_generate_wizard_views.xml',
        'wizard/account_retention_cancel_wizard_views.xml',
        'wizard/account_move_notes_views.xml',
        'views/account_tax_views.xml',
        'views/account_wh_config_views.xml',
        'views/product_template_views.xml',
        'views/account_ve_book_views.xml',
        'wizard/account_ve_seniat_file_views.xml',
        'security/ir.access.csv',
    ],
    'images': [
        'static/description/banner.png',
    ],
    'price': 450.00,
    'currency': 'USD',
    'installable': True,
    'application': True,
    'auto_install': False,
    'pre_init_hook': 'pre_init_hook',
    'post_init_hook': 'post_init_hook',
}
