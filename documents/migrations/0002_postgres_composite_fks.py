from django.db import migrations


def add_composite_fks(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            'ALTER TABLE document ADD CONSTRAINT fk_document_tenant_previous '
            'FOREIGN KEY (tenant_id, previous_version_id) REFERENCES document (tenant_id, id) '
            'DEFERRABLE INITIALLY DEFERRED;'
        )


def drop_composite_fks(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            'ALTER TABLE document DROP CONSTRAINT IF EXISTS fk_document_tenant_previous;'
        )


class Migration(migrations.Migration):
    dependencies = [
        ('documents', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(add_composite_fks, drop_composite_fks),
    ]
