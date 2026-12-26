from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'
PATIENT_TABLES = (
    'payer',
    'patient',
    'patient_identifier',
    'patient_identity_case',
    'affiliation',
    'patient_authorization',
)

COMPOSITE_FKS = [
    (
        'patient_identifier',
        'fk_patient_id_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'patient_identity_case',
        'fk_id_case_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'patient_identity_case',
        'fk_id_case_tenant_candidate',
        'FOREIGN KEY (tenant_id, candidate_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'patient_identity_case',
        'fk_id_case_tenant_reviewer',
        'FOREIGN KEY (tenant_id, reviewed_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'affiliation',
        'fk_affiliation_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'affiliation',
        'fk_affiliation_tenant_payer',
        'FOREIGN KEY (tenant_id, payer_id) REFERENCES payer (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'patient_authorization',
        'fk_patient_auth_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'patient_authorization',
        'fk_patient_auth_tenant_document',
        'FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE {table} ADD CONSTRAINT {name} {definition};')
        for table in PATIENT_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in PATIENT_TABLES:
                cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON {table} TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(PATIENT_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('patients', '0001_initial'),
        ('accounts', '0002_postgres_composite_fks'),
        ('documents', '0002_postgres_composite_fks'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
