from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'
PRACTITIONER_TABLES = ('practitioner', 'service', 'practitioner_service')

COMPOSITE_FKS = [
    (
        'practitioner',
        'fk_practitioner_tenant_membership',
        'FOREIGN KEY (tenant_id, membership_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service',
        'fk_service_tenant_branch',
        'FOREIGN KEY (tenant_id, branch_id) REFERENCES branch (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'practitioner_service',
        'fk_pract_service_tenant_practitioner',
        'FOREIGN KEY (tenant_id, practitioner_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'practitioner_service',
        'fk_pract_service_tenant_service',
        'FOREIGN KEY (tenant_id, service_id) REFERENCES service (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE {table} ADD CONSTRAINT {name} {definition};')
        for table in PRACTITIONER_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in PRACTITIONER_TABLES:
                cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON {table} TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(PRACTITIONER_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('practitioners', '0001_initial'),
        ('accounts', '0002_postgres_composite_fks'),
        ('tenants', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
