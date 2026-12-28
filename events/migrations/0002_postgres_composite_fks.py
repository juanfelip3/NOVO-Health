from django.db import migrations


def add_composite_fks(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            'ALTER TABLE inbox_event ADD CONSTRAINT fk_inbox_tenant_event '
            'FOREIGN KEY (tenant_id, event_id) REFERENCES outbox_event (tenant_id, id) '
            'DEFERRABLE INITIALLY DEFERRED;'
        )


def drop_composite_fks(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            'ALTER TABLE inbox_event DROP CONSTRAINT IF EXISTS fk_inbox_tenant_event;'
        )


class Migration(migrations.Migration):
    dependencies = [
        ('events', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(add_composite_fks, drop_composite_fks),
    ]
