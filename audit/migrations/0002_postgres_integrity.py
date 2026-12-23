from django.db import migrations

APPEND_ONLY_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION audit_event_prevent_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_event is append-only: % is forbidden', TG_OP;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_event_append_only ON audit_event;
CREATE TRIGGER trg_audit_event_append_only
BEFORE UPDATE OR DELETE ON audit_event
FOR EACH ROW EXECUTE FUNCTION audit_event_prevent_mutation();
"""

DROP_APPEND_ONLY_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS trg_audit_event_append_only ON audit_event;
DROP FUNCTION IF EXISTS audit_event_prevent_mutation();
"""


def add_postgres_integrity(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            'ALTER TABLE audit_event ADD CONSTRAINT fk_audit_tenant_actor '
            'FOREIGN KEY (tenant_id, actor_id) REFERENCES membership (tenant_id, id) '
            'DEFERRABLE INITIALLY DEFERRED;'
        )
        cursor.execute(APPEND_ONLY_TRIGGER_SQL)


def drop_postgres_integrity(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(DROP_APPEND_ONLY_TRIGGER_SQL)
        cursor.execute(
            'ALTER TABLE audit_event DROP CONSTRAINT IF EXISTS fk_audit_tenant_actor;'
        )


class Migration(migrations.Migration):
    dependencies = [
        ('audit', '0001_initial'),
        ('accounts', '0002_postgres_composite_fks'),
    ]

    operations = [
        migrations.RunPython(add_postgres_integrity, drop_postgres_integrity),
    ]
