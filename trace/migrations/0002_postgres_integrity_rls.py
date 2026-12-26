from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'

TRACE_TABLES = (
    'source_coverage',
    'care_journey',
    'care_requirement',
    'care_requirement_evidence',
    'trace_event',
    'reconciliation',
    'reconciliation_evidence',
    'care_alert',
    'alert_action',
    'metric_snapshot',
)

COMPOSITE_FKS = [
    (
        'source_coverage',
        'fk_srccov_tenant_source',
        'FOREIGN KEY (tenant_id, source_id) REFERENCES source_system (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'source_coverage',
        'fk_srccov_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_journey',
        'fk_carejrn_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_journey',
        'fk_carejrn_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_requirement',
        'fk_carereq_tenant_journey',
        'FOREIGN KEY (tenant_id, journey_id) REFERENCES care_journey (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_requirement',
        'fk_carereq_tenant_order_item',
        'FOREIGN KEY (tenant_id, order_item_id) REFERENCES order_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_requirement_evidence',
        'fk_carereqev_tenant_req',
        'FOREIGN KEY (tenant_id, requirement_id) REFERENCES care_requirement (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_requirement_evidence',
        'fk_carereqev_tenant_srv',
        'FOREIGN KEY (tenant_id, service_delivery_id) REFERENCES service_delivery (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_requirement_evidence',
        'fk_carereqev_tenant_disp',
        'FOREIGN KEY (tenant_id, dispensation_id) REFERENCES dispensation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_requirement_evidence',
        'fk_carereqev_tenant_verified_by',
        'FOREIGN KEY (tenant_id, verified_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'trace_event',
        'fk_traceev_tenant_journey',
        'FOREIGN KEY (tenant_id, journey_id) REFERENCES care_journey (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'trace_event',
        'fk_traceev_tenant_req',
        'FOREIGN KEY (tenant_id, requirement_id) REFERENCES care_requirement (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'trace_event',
        'fk_traceev_tenant_source',
        'FOREIGN KEY (tenant_id, source_id) REFERENCES source_system (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'trace_event',
        'fk_traceev_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation',
        'fk_recon_tenant_req',
        'FOREIGN KEY (tenant_id, requirement_id) REFERENCES care_requirement (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation',
        'fk_recon_tenant_inv_item',
        'FOREIGN KEY (tenant_id, invoice_item_id) REFERENCES invoice_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation',
        'fk_recon_tenant_supersedes',
        'FOREIGN KEY (tenant_id, supersedes_id) REFERENCES reconciliation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation',
        'fk_recon_tenant_coverage',
        'FOREIGN KEY (tenant_id, coverage_id) REFERENCES source_coverage (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation_evidence',
        'fk_reconev_tenant_recon',
        'FOREIGN KEY (tenant_id, reconciliation_id) REFERENCES reconciliation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation_evidence',
        'fk_reconev_tenant_alloc',
        'FOREIGN KEY (tenant_id, allocation_id) REFERENCES invoice_item_allocation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation_evidence',
        'fk_reconev_tenant_reqev',
        'FOREIGN KEY (tenant_id, requirement_evidence_id) REFERENCES care_requirement_evidence (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'reconciliation_evidence',
        'fk_reconev_tenant_doc',
        'FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_alert',
        'fk_alert_tenant_req',
        'FOREIGN KEY (tenant_id, requirement_id) REFERENCES care_requirement (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_alert',
        'fk_alert_tenant_recon',
        'FOREIGN KEY (tenant_id, reconciliation_id) REFERENCES reconciliation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'care_alert',
        'fk_alert_tenant_assigned_to',
        'FOREIGN KEY (tenant_id, assigned_to_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'alert_action',
        'fk_alertact_tenant_alert',
        'FOREIGN KEY (tenant_id, alert_id) REFERENCES care_alert (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'alert_action',
        'fk_alertact_tenant_actor',
        'FOREIGN KEY (tenant_id, actor_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'alert_action',
        'fk_alertact_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE "{table}" ADD CONSTRAINT {name} {definition};')
        for table in TRACE_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in TRACE_TABLES:
                cursor.execute(f'REVOKE ALL ON "{table}" FROM {RUNTIME_ROLE};')
                if table in ('reconciliation', 'reconciliation_evidence', 'alert_action'):
                    cursor.execute(f'GRANT SELECT, INSERT ON "{table}" TO {RUNTIME_ROLE};')
                else:
                    cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON "{table}" TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(TRACE_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('trace', '0001_initial'),
        ('accounts', '0001_initial'),
        ('billing', '0002_postgres_integrity_rls'),
        ('clinical', '0002_postgres_integrity_rls'),
        ('documents', '0001_initial'),
        ('orders', '0002_postgres_integrity_rls'),
        ('patients', '0002_postgres_integrity_rls'),
        ('regulatory', '0002_postgres_integrity_rls'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
