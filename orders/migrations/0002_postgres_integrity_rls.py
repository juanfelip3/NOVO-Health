from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'

ORDERS_TABLES = (
    'medical_order',
    'order_item',
    'authorization',
    'source_system',
    'external_identifier',
    'service_delivery',
    'dispensation',
)

COMPOSITE_FKS = [
    (
        'medical_order',
        'fk_medorder_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'medical_order',
        'fk_medorder_tenant_author',
        'FOREIGN KEY (tenant_id, author_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'medical_order',
        'fk_medorder_tenant_prev',
        'FOREIGN KEY (tenant_id, previous_order_id) REFERENCES medical_order (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'medical_order',
        'fk_medorder_tenant_cancelled_by',
        'FOREIGN KEY (tenant_id, cancelled_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'order_item',
        'fk_orderitem_tenant_order',
        'FOREIGN KEY (tenant_id, order_id) REFERENCES medical_order (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'authorization',
        'fk_auth_tenant_order_item',
        'FOREIGN KEY (tenant_id, order_item_id) REFERENCES order_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'authorization',
        'fk_auth_tenant_payer',
        'FOREIGN KEY (tenant_id, payer_id) REFERENCES payer (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'authorization',
        'fk_auth_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'external_identifier',
        'fk_extid_tenant_source',
        'FOREIGN KEY (tenant_id, source_id) REFERENCES source_system (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service_delivery',
        'fk_srvdeliv_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service_delivery',
        'fk_srvdeliv_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service_delivery',
        'fk_srvdeliv_tenant_order_item',
        'FOREIGN KEY (tenant_id, order_item_id) REFERENCES order_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service_delivery',
        'fk_srvdeliv_tenant_source',
        'FOREIGN KEY (tenant_id, source_id) REFERENCES source_system (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service_delivery',
        'fk_srvdeliv_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service_delivery',
        'fk_srvdeliv_tenant_recorded_by',
        'FOREIGN KEY (tenant_id, recorded_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'service_delivery',
        'fk_srvdeliv_tenant_reverses',
        'FOREIGN KEY (tenant_id, reverses_id) REFERENCES service_delivery (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'dispensation',
        'fk_disp_tenant_order_item',
        'FOREIGN KEY (tenant_id, order_item_id) REFERENCES order_item (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'dispensation',
        'fk_disp_tenant_source',
        'FOREIGN KEY (tenant_id, source_id) REFERENCES source_system (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'dispensation',
        'fk_disp_tenant_evidence',
        'FOREIGN KEY (tenant_id, evidence_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'dispensation',
        'fk_disp_tenant_recorded_by',
        'FOREIGN KEY (tenant_id, recorded_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'dispensation',
        'fk_disp_tenant_reverses',
        'FOREIGN KEY (tenant_id, reverses_id) REFERENCES dispensation (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'dispensation',
        'fk_disp_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]

TRIGGERS_SQL = """
CREATE OR REPLACE FUNCTION novo_forbid_issued_order_item_mutation()
RETURNS trigger AS $$
DECLARE
    ord_status varchar(20);
BEGIN
    SELECT status INTO ord_status FROM medical_order WHERE id = OLD.order_id;
    IF ord_status <> 'draft' THEN
        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'No puede eliminarse un ítem de una orden emitida o cerrada (DB-09).';
        END IF;
        IF NEW.code_id <> OLD.code_id
           OR NEW.kind <> OLD.kind
           OR NEW.quantity <> OLD.quantity
           OR NEW.unit_code <> OLD.unit_code
           OR NEW.dosage_instructions IS DISTINCT FROM OLD.dosage_instructions
           OR NEW.instructions_data IS DISTINCT FROM OLD.instructions_data THEN
            RAISE EXCEPTION 'Una orden emitida no permite modificar cantidades ni instrucciones (DB-09).';
        END IF;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION novo_forbid_delivery_delete_or_tamper()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Los eventos de % no pueden eliminarse; registre un reverso explícito (DB-11).', TG_TABLE_NAME;
    END IF;
    IF NEW.quantity <> OLD.quantity
       OR NEW.unit_code <> OLD.unit_code
       OR NEW.patient_id <> OLD.patient_id
       OR NEW.source_id <> OLD.source_id
       OR NEW.reverses_id IS DISTINCT FROM OLD.reverses_id THEN
        RAISE EXCEPTION 'Los datos sustantivos de % son inmutables (DB-11).', TG_TABLE_NAME;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_order_item_issued_immutable ON order_item;
CREATE TRIGGER trg_order_item_issued_immutable
BEFORE UPDATE OR DELETE ON order_item
FOR EACH ROW EXECUTE FUNCTION novo_forbid_issued_order_item_mutation();

DROP TRIGGER IF EXISTS trg_service_delivery_immutable ON service_delivery;
CREATE TRIGGER trg_service_delivery_immutable
BEFORE UPDATE OR DELETE ON service_delivery
FOR EACH ROW EXECUTE FUNCTION novo_forbid_delivery_delete_or_tamper();

DROP TRIGGER IF EXISTS trg_dispensation_immutable ON dispensation;
CREATE TRIGGER trg_dispensation_immutable
BEFORE UPDATE OR DELETE ON dispensation
FOR EACH ROW EXECUTE FUNCTION novo_forbid_delivery_delete_or_tamper();
"""

DROP_TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS trg_dispensation_immutable ON dispensation;
DROP TRIGGER IF EXISTS trg_service_delivery_immutable ON service_delivery;
DROP TRIGGER IF EXISTS trg_order_item_issued_immutable ON order_item;
DROP FUNCTION IF EXISTS novo_forbid_delivery_delete_or_tamper();
DROP FUNCTION IF EXISTS novo_forbid_issued_order_item_mutation();
"""


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE "{table}" ADD CONSTRAINT {name} {definition};')
        cursor.execute(TRIGGERS_SQL)
        for table in ORDERS_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in ORDERS_TABLES:
                cursor.execute(f'REVOKE ALL ON "{table}" FROM {RUNTIME_ROLE};')
                if table == 'order_item':
                    cursor.execute(
                        f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO {RUNTIME_ROLE};'
                    )
                else:
                    cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON "{table}" TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(ORDERS_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        cursor.execute(DROP_TRIGGERS_SQL)
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('orders', '0001_initial'),
        ('accounts', '0001_initial'),
        ('clinical', '0002_postgres_integrity_rls'),
        ('documents', '0001_initial'),
        ('patients', '0002_postgres_integrity_rls'),
        ('practitioners', '0002_postgres_integrity_rls'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
