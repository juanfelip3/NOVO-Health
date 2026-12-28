from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'

BILLING_TABLES = (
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
)

COMPOSITE_FKS = [
    (
        'contract',
        'fk_contract_tenant_payer',
        'FOREIGN KEY (tenant_id, payer_id) REFERENCES payer (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'contract',
        'fk_contract_tenant_document',
        'FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'tariff',
        'fk_tariff_tenant_contract',
        'FOREIGN KEY (tenant_id, contract_id) REFERENCES contract (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice',
        'fk_invoice_tenant_payer',
        'FOREIGN KEY (tenant_id, payer_id) REFERENCES payer (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice',
        'fk_invoice_tenant_contract',
        'FOREIGN KEY (tenant_id, contract_id) REFERENCES contract (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice',
        'fk_invoice_tenant_xml_doc',
        'FOREIGN KEY (tenant_id, xml_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice',
        'fk_invoice_tenant_resp_doc',
        'FOREIGN KEY (tenant_id, response_document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_party',
        'fk_invparty_tenant_invoice',
        'FOREIGN KEY (tenant_id, invoice_id) REFERENCES invoice (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_party',
        'fk_invparty_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_party',
        'fk_invparty_tenant_payer',
        'FOREIGN KEY (tenant_id, payer_id) REFERENCES payer (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_item',
        'fk_invitem_tenant_invoice',
        'FOREIGN KEY (tenant_id, invoice_id) REFERENCES invoice (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_item',
        'fk_invitem_tenant_tariff',
        'FOREIGN KEY (tenant_id, tariff_id) REFERENCES tariff (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_item',
        'fk_invitem_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_item_allocation',
        'fk_invalloc_tenant_inv_item',
        'FOREIGN KEY (tenant_id, invoice_item_id) REFERENCES invoice_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_item_allocation',
        'fk_invalloc_tenant_srv_deliv',
        'FOREIGN KEY (tenant_id, service_delivery_id) REFERENCES service_delivery (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'invoice_item_allocation',
        'fk_invalloc_tenant_disp',
        'FOREIGN KEY (tenant_id, dispensation_id) REFERENCES dispensation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'billing_adjustment',
        'fk_badj_tenant_invoice',
        'FOREIGN KEY (tenant_id, invoice_id) REFERENCES invoice (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'billing_adjustment',
        'fk_badj_tenant_document',
        'FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'billing_adjustment_item',
        'fk_badjitem_tenant_adj',
        'FOREIGN KEY (tenant_id, adjustment_id) REFERENCES billing_adjustment (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'billing_adjustment_item',
        'fk_badjitem_tenant_inv_item',
        'FOREIGN KEY (tenant_id, invoice_item_id) REFERENCES invoice_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'filing',
        'fk_filing_tenant_invoice',
        'FOREIGN KEY (tenant_id, invoice_id) REFERENCES invoice (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'filing',
        'fk_filing_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'claim',
        'fk_claim_tenant_filing',
        'FOREIGN KEY (tenant_id, filing_id) REFERENCES filing (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'claim',
        'fk_claim_tenant_inv_item',
        'FOREIGN KEY (tenant_id, invoice_item_id) REFERENCES invoice_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'claim_response',
        'fk_claimresp_tenant_claim',
        'FOREIGN KEY (tenant_id, claim_id) REFERENCES claim (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'claim_response',
        'fk_claimresp_tenant_doc',
        'FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'receivable',
        'fk_receivable_tenant_invoice',
        'FOREIGN KEY (tenant_id, invoice_id) REFERENCES invoice (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'payment',
        'fk_payment_tenant_payer',
        'FOREIGN KEY (tenant_id, payer_id) REFERENCES payer (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'payment',
        'fk_payment_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'payment_allocation',
        'fk_payalloc_tenant_payment',
        'FOREIGN KEY (tenant_id, payment_id) REFERENCES payment (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'payment_allocation',
        'fk_payalloc_tenant_receivable',
        'FOREIGN KEY (tenant_id, receivable_id) REFERENCES receivable (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]

TRIGGERS_SQL = """
CREATE OR REPLACE FUNCTION novo_forbid_issued_invoice_child_mutation()
RETURNS trigger AS $$
DECLARE
    inv_status varchar(25);
BEGIN
    SELECT status INTO inv_status FROM invoice WHERE id = OLD.invoice_id;
    IF inv_status <> 'draft' THEN
        RAISE EXCEPTION 'Una factura emitida es inmutable y no admite % en % (DB-13).', TG_OP, TG_TABLE_NAME;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_invoice_item_issued_immutable ON invoice_item;
CREATE TRIGGER trg_invoice_item_issued_immutable
BEFORE UPDATE OR DELETE ON invoice_item
FOR EACH ROW EXECUTE FUNCTION novo_forbid_issued_invoice_child_mutation();

DROP TRIGGER IF EXISTS trg_invoice_party_issued_immutable ON invoice_party;
CREATE TRIGGER trg_invoice_party_issued_immutable
BEFORE UPDATE OR DELETE ON invoice_party
FOR EACH ROW EXECUTE FUNCTION novo_forbid_issued_invoice_child_mutation();
"""

DROP_TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS trg_invoice_party_issued_immutable ON invoice_party;
DROP TRIGGER IF EXISTS trg_invoice_item_issued_immutable ON invoice_item;
DROP FUNCTION IF EXISTS novo_forbid_issued_invoice_child_mutation();
"""


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE "{table}" ADD CONSTRAINT {name} {definition};')
        cursor.execute(TRIGGERS_SQL)
        for table in BILLING_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in BILLING_TABLES:
                cursor.execute(f'REVOKE ALL ON "{table}" FROM {RUNTIME_ROLE};')
                if table == 'invoice_item':
                    cursor.execute(
                        f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO {RUNTIME_ROLE};'
                    )
                else:
                    cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON "{table}" TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(BILLING_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        cursor.execute(DROP_TRIGGERS_SQL)
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('billing', '0001_initial'),
        ('documents', '0001_initial'),
        ('orders', '0002_postgres_integrity_rls'),
        ('patients', '0002_postgres_integrity_rls'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
