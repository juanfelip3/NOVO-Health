from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'

REGULATORY_TENANT_TABLES = (
    'integration_config',
    'integration_operation',
    'integration_attempt',
    'rips_document',
    'rips_submission',
    'rda_document',
    'rda_submission',
    'validation_run',
    'validation_result',
)

REGULATORY_GLOBAL_TABLES = ('regulatory_release', 'validation_rule')

COMPOSITE_FKS = [
    (
        'integration_config',
        'fk_integcfg_tenant_source',
        'FOREIGN KEY (tenant_id, source_id) REFERENCES source_system (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'integration_operation',
        'fk_integop_tenant_config',
        'FOREIGN KEY (tenant_id, config_id) REFERENCES integration_config (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'integration_operation',
        'fk_integop_tenant_req_doc',
        'FOREIGN KEY (tenant_id, request_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'integration_operation',
        'fk_integop_tenant_resp_doc',
        'FOREIGN KEY (tenant_id, response_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'integration_attempt',
        'fk_integatt_tenant_op',
        'FOREIGN KEY (tenant_id, operation_id) REFERENCES integration_operation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'integration_attempt',
        'fk_integatt_tenant_resp_doc',
        'FOREIGN KEY (tenant_id, response_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_document',
        'fk_ripsdoc_tenant_invoice',
        'FOREIGN KEY (tenant_id, invoice_id) REFERENCES invoice (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_document',
        'fk_ripsdoc_tenant_adjustment',
        'FOREIGN KEY (tenant_id, adjustment_id) REFERENCES billing_adjustment (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_document',
        'fk_ripsdoc_tenant_json_doc',
        'FOREIGN KEY (tenant_id, json_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_document',
        'fk_ripsdoc_tenant_fev_doc',
        'FOREIGN KEY (tenant_id, fev_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_document',
        'fk_ripsdoc_tenant_prev',
        'FOREIGN KEY (tenant_id, previous_id) REFERENCES rips_document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_submission',
        'fk_ripssub_tenant_rips',
        'FOREIGN KEY (tenant_id, rips_id) REFERENCES rips_document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_submission',
        'fk_ripssub_tenant_op',
        'FOREIGN KEY (tenant_id, operation_id) REFERENCES integration_operation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rips_submission',
        'fk_ripssub_tenant_resp_doc',
        'FOREIGN KEY (tenant_id, response_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_document',
        'fk_rdadoc_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_document',
        'fk_rdadoc_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_document',
        'fk_rdadoc_tenant_disp',
        'FOREIGN KEY (tenant_id, dispensation_id) REFERENCES dispensation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_document',
        'fk_rdadoc_tenant_payload_doc',
        'FOREIGN KEY (tenant_id, payload_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_document',
        'fk_rdadoc_tenant_prev',
        'FOREIGN KEY (tenant_id, previous_id) REFERENCES rda_document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_submission',
        'fk_rdasub_tenant_rda',
        'FOREIGN KEY (tenant_id, rda_id) REFERENCES rda_document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_submission',
        'fk_rdasub_tenant_op',
        'FOREIGN KEY (tenant_id, operation_id) REFERENCES integration_operation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'rda_submission',
        'fk_rdasub_tenant_resp_doc',
        'FOREIGN KEY (tenant_id, response_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'validation_run',
        'fk_valrun_tenant_rips',
        'FOREIGN KEY (tenant_id, rips_id) REFERENCES rips_document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'validation_run',
        'fk_valrun_tenant_rda',
        'FOREIGN KEY (tenant_id, rda_id) REFERENCES rda_document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'validation_run',
        'fk_valrun_tenant_op',
        'FOREIGN KEY (tenant_id, operation_id) REFERENCES integration_operation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'validation_run',
        'fk_valrun_tenant_resp_doc',
        'FOREIGN KEY (tenant_id, response_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'validation_result',
        'fk_valres_tenant_run',
        'FOREIGN KEY (tenant_id, run_id) REFERENCES validation_run (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE "{table}" ADD CONSTRAINT {name} {definition};')
        for table in REGULATORY_TENANT_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in (*REGULATORY_TENANT_TABLES, *REGULATORY_GLOBAL_TABLES):
                cursor.execute(f'REVOKE ALL ON "{table}" FROM {RUNTIME_ROLE};')
                cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON "{table}" TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(REGULATORY_TENANT_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('regulatory', '0001_initial'),
        ('billing', '0002_postgres_integrity_rls'),
        ('clinical', '0002_postgres_integrity_rls'),
        ('documents', '0001_initial'),
        ('orders', '0002_postgres_integrity_rls'),
        ('patients', '0002_postgres_integrity_rls'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
