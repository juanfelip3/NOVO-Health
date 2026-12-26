from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'
CORE_RLS_TABLES = (
    'branch',
    'role',
    'membership',
    'membership_grant',
    'audit_event',
    'document',
    'outbox_event',
    'inbox_event',
)


def enable_rls_and_grants(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return

    with schema_editor.connection.cursor() as cursor:
        for table in CORE_RLS_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            cursor.execute(f'GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE};')
            for table in CORE_RLS_TABLES:
                if table == 'audit_event':
                    cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                    cursor.execute(f'GRANT SELECT, INSERT ON {table} TO {RUNTIME_ROLE};')
                else:
                    cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                    cursor.execute(
                        f'GRANT SELECT, INSERT, UPDATE ON {table} TO {RUNTIME_ROLE};'
                    )


def disable_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(CORE_RLS_TABLES):
            cursor.execute(build_disable_rls_sql(table))


class Migration(migrations.Migration):
    dependencies = [
        ('events', '0002_postgres_composite_fks'),
        ('tenants', '0001_initial'),
        ('accounts', '0002_postgres_composite_fks'),
        ('audit', '0003_alter_auditevent_metadata'),
        ('documents', '0002_postgres_composite_fks'),
    ]

    operations = [
        migrations.RunPython(enable_rls_and_grants, disable_rls),
    ]
