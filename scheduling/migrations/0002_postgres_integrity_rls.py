from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'
SCHEDULING_TABLES = ('schedule_block', 'appointment', 'admission')

COMPOSITE_FKS = [
    (
        'schedule_block',
        'fk_sched_block_tenant_practitioner',
        'FOREIGN KEY (tenant_id, practitioner_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'schedule_block',
        'fk_sched_block_tenant_service',
        'FOREIGN KEY (tenant_id, service_id) REFERENCES service (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'appointment',
        'fk_appt_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'appointment',
        'fk_appt_tenant_practitioner',
        'FOREIGN KEY (tenant_id, practitioner_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'appointment',
        'fk_appt_tenant_service',
        'FOREIGN KEY (tenant_id, service_id) REFERENCES service (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'admission',
        'fk_admission_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'admission',
        'fk_admission_tenant_appointment',
        'FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointment (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'admission',
        'fk_admission_tenant_branch',
        'FOREIGN KEY (tenant_id, branch_id) REFERENCES branch (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'admission',
        'fk_admission_tenant_payer',
        'FOREIGN KEY (tenant_id, payer_id) REFERENCES payer (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]

GIST_EXCLUSION_SQL = """
ALTER TABLE appointment
ADD CONSTRAINT excl_appointment_no_overlap
EXCLUDE USING gist (
    tenant_id WITH =,
    practitioner_id WITH =,
    tstzrange(starts_at, ends_at, '[)') WITH &&
)
WHERE (status IN ('scheduled', 'attended'));
"""


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE {table} ADD CONSTRAINT {name} {definition};')
        cursor.execute(GIST_EXCLUSION_SQL)
        for table in SCHEDULING_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in SCHEDULING_TABLES:
                cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON {table} TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(SCHEDULING_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        cursor.execute(
            'ALTER TABLE appointment DROP CONSTRAINT IF EXISTS excl_appointment_no_overlap;'
        )
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('scheduling', '0001_initial'),
        ('practitioners', '0002_postgres_integrity_rls'),
        ('patients', '0002_postgres_integrity_rls'),
        ('tenants', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
