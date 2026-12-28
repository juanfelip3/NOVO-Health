from django.db import migrations


COMPOSITE_FKS = [
    (
        'fk_grant_tenant_membership',
        'FOREIGN KEY (tenant_id, membership_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'fk_grant_tenant_role',
        'FOREIGN KEY (tenant_id, role_id) REFERENCES role (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'fk_grant_tenant_branch',
        'FOREIGN KEY (tenant_id, branch_id) REFERENCES branch (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'fk_grant_tenant_granted_by',
        'FOREIGN KEY (tenant_id, granted_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]


def add_composite_fks(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE membership_grant ADD CONSTRAINT {name} {definition};')


def drop_composite_fks(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE membership_grant DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0001_initial'),
        ('tenants', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(add_composite_fks, drop_composite_fks),
    ]
