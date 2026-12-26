from contextlib import contextmanager
from uuid import UUID

from django.db import connection, transaction

RLS_TENANT_SETTING = 'app.current_tenant_id'

RLS_TENANT_TABLES: tuple[str, ...] = (
    'branch',
    'role',
    'membership',
    'membership_grant',
    'audit_event',
    'document',
    'outbox_event',
    'inbox_event',
    'practitioner',
    'service',
    'practitioner_service',
    'payer',
    'patient',
    'patient_identifier',
    'patient_identity_case',
    'affiliation',
    'patient_authorization',
    'schedule_block',
    'appointment',
    'admission',
    'medical_record',
    'clinical_template',
    'encounter',
    'encounter_snapshot',
    'clinical_note',
    'clinical_amendment',
    'clinical_history',
    'observation',
    'diagnosis',
    'medical_order',
    'order_item',
    'authorization',
    'source_system',
    'external_identifier',
    'service_delivery',
    'dispensation',
    'contract',
    'tariff',
    'invoice',
    'invoice_party',
    'invoice_item',
    'invoice_item_allocation',
    'billing_adjustment',
    'billing_adjustment_item',
    'filing',
    'claim',
    'claim_response',
    'receivable',
    'payment',
    'payment_allocation',
    'integration_config',
    'integration_operation',
    'integration_attempt',
    'rips_document',
    'rips_submission',
    'rda_document',
    'rda_submission',
    'validation_run',
    'validation_result',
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


def set_rls_tenant(tenant_id: UUID | str, *, local: bool = True) -> None:
    """Fija el tenant activo en PostgreSQL para políticas RLS (no-op en SQLite)."""
    if connection.vendor != 'postgresql':
        return
    normalized = str(UUID(str(tenant_id)))
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT set_config(%s, %s, %s);',
            [RLS_TENANT_SETTING, normalized, local],
        )


def clear_rls_tenant(*, local: bool = False) -> None:
    """Limpia el tenant activo en PostgreSQL para evitar fugas en conexiones reutilizadas."""
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT set_config(%s, %s, %s);',
            [RLS_TENANT_SETTING, '', local],
        )


@contextmanager
def rls_tenant_context(tenant_id: UUID | str):
    """Abre una transacción con contexto RLS aislado al tenant indicado (fail-closed al salir)."""
    with transaction.atomic():
        set_rls_tenant(tenant_id, local=True)
        try:
            yield
        finally:
            clear_rls_tenant(local=True)


def build_enable_rls_sql(table_name: str) -> str:
    policy_name = f'rls_{table_name}_tenant_isolation'
    return (
        f'ALTER TABLE "{table_name}" ENABLE ROW LEVEL SECURITY;\n'
        f'DROP POLICY IF EXISTS {policy_name} ON "{table_name}";\n'
        f'CREATE POLICY {policy_name} ON "{table_name}"\n'
        f'  USING (\n'
        f"    NULLIF(current_setting('{RLS_TENANT_SETTING}', true), '') IS NOT NULL\n"
        f"    AND tenant_id = NULLIF(current_setting('{RLS_TENANT_SETTING}', true), '')::uuid\n"
        f'  )\n'
        f'  WITH CHECK (\n'
        f"    NULLIF(current_setting('{RLS_TENANT_SETTING}', true), '') IS NOT NULL\n"
        f"    AND tenant_id = NULLIF(current_setting('{RLS_TENANT_SETTING}', true), '')::uuid\n"
        f'  );'
    )


def build_disable_rls_sql(table_name: str) -> str:
    policy_name = f'rls_{table_name}_tenant_isolation'
    return (
        f'DROP POLICY IF EXISTS {policy_name} ON "{table_name}";\n'
        f'ALTER TABLE "{table_name}" DISABLE ROW LEVEL SECURITY;'
    )
