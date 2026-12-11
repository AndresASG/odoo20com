import importlib.util
from pathlib import Path

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

MIGRATION_DIR = Path(__file__).resolve().parent.parent / 'migrations' / '20.0.1.0.0'


def _load_migration(filename):
    spec = importlib.util.spec_from_file_location(filename.replace('-', '_'), MIGRATION_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install', 'l10n_ve_dmp')
class TestMigration19To20(AccountTestInvoicingCommon):
    """Verifies the 19.0 -> 20.0 migration scripts (pre-migrate.py and post-migrate.py):
    - Backfilling islr_person_type from removed people_type_company / people_type_individual
    - Mapping removed 'ppjnd' -> 'pjdo'
    - Moving Venezuelan cédulas from vat to additional_identifiers['VE_CI']
    - Idempotency when executed on an already-migrated 20.0 database."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template('ve')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.venezuela = cls.env.ref('base.ve')
        cls.state = cls.env['res.country.state'].search([('country_id', '=', cls.venezuela.id)], limit=1)

    def test_pre_and_post_migration_from_v19_state(self):
        pre = _load_migration('pre-migrate.py')
        post = _load_migration('post-migrate.py')
        cr = self.env.cr

        Partner = self.env['res.partner'].with_company(self.company)
        p_company = Partner.create({
            'name': 'Empresa Migracion C.A.',
            'vat': 'J405551110',
            'country_id': self.venezuela.id,
            'state_id': self.state.id,
            'islr_person_type': 'pjdo',
        })
        p_person = Partner.create({
            'name': 'Persona Migracion',
            'vat': 'V123456781',
            'country_id': self.venezuela.id,
            'islr_person_type': 'pnre',
        })
        p_ppjnd = Partner.create({
            'name': 'Empresa EP Migracion',
            'vat': 'J405552229',
            'country_id': self.venezuela.id,
            'state_id': self.state.id,
            'islr_person_type': 'pjdo',
        })
        p_cedula = Partner.create({
            'name': 'Cedula Antigua',
            'country_id': self.venezuela.id,
        })
        self.env.flush_all()

        # Simulate v19 schema & legacy data inside the test transaction (rolled back automatically)
        cr.execute("ALTER TABLE res_partner ADD COLUMN IF NOT EXISTS people_type_company varchar")
        cr.execute("ALTER TABLE res_partner ADD COLUMN IF NOT EXISTS people_type_individual varchar")
        cr.execute(
            "UPDATE res_partner SET islr_person_type = NULL, people_type_company = 'pjnd' WHERE id = %s",
            (p_company.id,),
        )
        cr.execute(
            "UPDATE res_partner SET islr_person_type = NULL, people_type_individual = 'pnnr' WHERE id = %s",
            (p_person.id,),
        )
        cr.execute(
            "UPDATE res_partner SET islr_person_type = 'ppjnd' WHERE id = %s",
            (p_ppjnd.id,),
        )
        # Simulate an untyped Venezuelan cédula sitting in vat before 20.0
        cr.execute(
            "UPDATE res_partner SET vat = 'V-14.222.333', additional_identifiers = NULL WHERE id = %s",
            (p_cedula.id,),
        )

        # Run pre-migrate and post-migrate as Odoo does during 19.0 -> 20.0 upgrade
        pre.migrate(cr, '19.0.1.5.22')
        post.migrate(cr, '19.0.1.5.22')
        self.env.invalidate_all()

        self.assertEqual(p_company.islr_person_type, 'pjnd', 'Recovered from people_type_company')
        self.assertEqual(p_person.islr_person_type, 'pnnr', 'Recovered from people_type_individual')
        self.assertEqual(p_ppjnd.islr_person_type, 'pjdo', 'Mapped removed ppjnd -> pjdo')
        self.assertFalse(p_cedula.vat, 'Cédula cleared from vat')
        self.assertEqual(p_cedula.additional_identifiers.get('VE_CI'), 'V14222333')

        # Re-running must be completely idempotent
        pre.migrate(cr, '19.0.1.5.22')
        post.migrate(cr, '19.0.1.5.22')
        self.env.invalidate_all()
        self.assertEqual(p_company.islr_person_type, 'pjnd')
        self.assertEqual(p_person.islr_person_type, 'pnnr')
        self.assertEqual(p_ppjnd.islr_person_type, 'pjdo')
        self.assertEqual(p_cedula.additional_identifiers.get('VE_CI'), 'V14222333')

    def test_pre_init_hook_binds_existing_venezuelan_states(self):
        from odoo.addons.l10n_ve_dmp.hooks import pre_init_hook

        car = self.env.ref('l10n_ve_dmp.est_ve_CAR')
        # Simulate a database where CAR already existed without the l10n_ve_dmp XML ID
        self.env['ir.model.data'].sudo().search([
            ('module', '=', 'l10n_ve_dmp'),
            ('name', '=', 'est_ve_CAR'),
        ]).unlink()
        self.assertFalse(self.env.ref('l10n_ve_dmp.est_ve_CAR', raise_if_not_found=False))

        pre_init_hook(self.env)
        self.assertEqual(self.env.ref('l10n_ve_dmp.est_ve_CAR'), car)
