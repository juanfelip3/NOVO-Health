from django.db import migrations

from tenants.rls import build_disable_rls_sql, build_enable_rls_sql

RUNTIME_ROLE = 'novo_health_app'

CLINICAL_TABLES = (
    'medical_record',
    'clinical_template',
    'encounter',
    'encounter_snapshot',
    'clinical_note',
    'clinical_amendment',
    'clinical_history',
    'observation',
    'diagnosis',
)

APPEND_ONLY_TABLES = ('encounter_snapshot', 'clinical_amendment', 'clinical_history')
UPDATABLE_TABLES = ('medical_record', 'clinical_template', 'encounter', 'clinical_note')
DRAFT_DELETABLE_TABLES = ('observation', 'diagnosis')

COMPOSITE_FKS = [
    (
        'medical_record',
        'fk_medrec_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter',
        'fk_encounter_tenant_record',
        'FOREIGN KEY (tenant_id, record_id) REFERENCES medical_record (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter',
        'fk_encounter_tenant_admission',
        'FOREIGN KEY (tenant_id, admission_id) REFERENCES admission (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter',
        'fk_encounter_tenant_practitioner',
        'FOREIGN KEY (tenant_id, practitioner_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter',
        'fk_encounter_tenant_service',
        'FOREIGN KEY (tenant_id, service_id) REFERENCES service (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter',
        'fk_encounter_tenant_patient',
        'FOREIGN KEY (tenant_id, patient_id) REFERENCES patient (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter',
        'fk_encounter_tenant_closed_by',
        'FOREIGN KEY (tenant_id, closed_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter_snapshot',
        'fk_encsnap_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter_snapshot',
        'fk_encsnap_tenant_document',
        'FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter_snapshot',
        'fk_encsnap_tenant_finalized_by',
        'FOREIGN KEY (tenant_id, finalized_by_id) REFERENCES membership (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'encounter_snapshot',
        'fk_encsnap_tenant_previous',
        'FOREIGN KEY (tenant_id, previous_id) REFERENCES encounter_snapshot (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_note',
        'fk_clinnote_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_note',
        'fk_clinnote_tenant_template',
        'FOREIGN KEY (tenant_id, template_id) REFERENCES clinical_template (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_note',
        'fk_clinnote_tenant_author',
        'FOREIGN KEY (tenant_id, author_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_amendment',
        'fk_clinamend_tenant_note',
        'FOREIGN KEY (tenant_id, note_id) REFERENCES clinical_note (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_amendment',
        'fk_clinamend_tenant_author',
        'FOREIGN KEY (tenant_id, author_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_amendment',
        'fk_clinamend_tenant_snapshot',
        'FOREIGN KEY (tenant_id, snapshot_id) REFERENCES encounter_snapshot (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_history',
        'fk_clinhist_tenant_record',
        'FOREIGN KEY (tenant_id, record_id) REFERENCES medical_record (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_history',
        'fk_clinhist_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_history',
        'fk_clinhist_tenant_recorded_by',
        'FOREIGN KEY (tenant_id, recorded_by_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'clinical_history',
        'fk_clinhist_tenant_previous',
        'FOREIGN KEY (tenant_id, previous_id) REFERENCES clinical_history (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'observation',
        'fk_obs_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'observation',
        'fk_obs_tenant_author',
        'FOREIGN KEY (tenant_id, author_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'diagnosis',
        'fk_diag_tenant_encounter',
        'FOREIGN KEY (tenant_id, encounter_id) REFERENCES encounter (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
    (
        'diagnosis',
        'fk_diag_tenant_author',
        'FOREIGN KEY (tenant_id, author_id) REFERENCES practitioner (tenant_id, id) DEFERRABLE INITIALLY DEFERRED',
    ),
]

IMMUTABILITY_TRIGGERS_SQL = """
CREATE OR REPLACE FUNCTION novo_forbid_immutable_clinical_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'La tabla % es inmutable (append-only) y no admite % (DB-07/DB-08).', TG_TABLE_NAME, TG_OP;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION novo_forbid_finalized_note_mutation()
RETURNS trigger AS $$
BEGIN
    IF OLD.finalized_at IS NOT NULL THEN
        RAISE EXCEPTION 'Una nota clínica definitiva es inmutable y no admite % (DB-07).', TG_OP;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION novo_forbid_closed_encounter_child_mutation()
RETURNS trigger AS $$
DECLARE
    enc_status varchar(20);
BEGIN
    SELECT status INTO enc_status FROM encounter WHERE id = OLD.encounter_id;
    IF enc_status IN ('closed', 'cancelled') THEN
        RAISE EXCEPTION 'No se permite % sobre % cuando la atención está cerrada o cancelada (DB-07).', TG_OP, TG_TABLE_NAME;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_encounter_snapshot_immutable ON encounter_snapshot;
CREATE TRIGGER trg_encounter_snapshot_immutable
BEFORE UPDATE OR DELETE ON encounter_snapshot
FOR EACH ROW EXECUTE FUNCTION novo_forbid_immutable_clinical_mutation();

DROP TRIGGER IF EXISTS trg_clinical_amendment_immutable ON clinical_amendment;
CREATE TRIGGER trg_clinical_amendment_immutable
BEFORE UPDATE OR DELETE ON clinical_amendment
FOR EACH ROW EXECUTE FUNCTION novo_forbid_immutable_clinical_mutation();

DROP TRIGGER IF EXISTS trg_clinical_history_immutable ON clinical_history;
CREATE TRIGGER trg_clinical_history_immutable
BEFORE UPDATE OR DELETE ON clinical_history
FOR EACH ROW EXECUTE FUNCTION novo_forbid_immutable_clinical_mutation();

DROP TRIGGER IF EXISTS trg_clinical_note_finalized_immutable ON clinical_note;
CREATE TRIGGER trg_clinical_note_finalized_immutable
BEFORE UPDATE OR DELETE ON clinical_note
FOR EACH ROW EXECUTE FUNCTION novo_forbid_finalized_note_mutation();

DROP TRIGGER IF EXISTS trg_observation_closed_immutable ON observation;
CREATE TRIGGER trg_observation_closed_immutable
BEFORE UPDATE OR DELETE ON observation
FOR EACH ROW EXECUTE FUNCTION novo_forbid_closed_encounter_child_mutation();

DROP TRIGGER IF EXISTS trg_diagnosis_closed_immutable ON diagnosis;
CREATE TRIGGER trg_diagnosis_closed_immutable
BEFORE UPDATE OR DELETE ON diagnosis
FOR EACH ROW EXECUTE FUNCTION novo_forbid_closed_encounter_child_mutation();
"""

DROP_TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS trg_diagnosis_closed_immutable ON diagnosis;
DROP TRIGGER IF EXISTS trg_observation_closed_immutable ON observation;
DROP TRIGGER IF EXISTS trg_clinical_note_finalized_immutable ON clinical_note;
DROP TRIGGER IF EXISTS trg_clinical_history_immutable ON clinical_history;
DROP TRIGGER IF EXISTS trg_clinical_amendment_immutable ON clinical_amendment;
DROP TRIGGER IF EXISTS trg_encounter_snapshot_immutable ON encounter_snapshot;
DROP FUNCTION IF EXISTS novo_forbid_closed_encounter_child_mutation();
DROP FUNCTION IF EXISTS novo_forbid_finalized_note_mutation();
DROP FUNCTION IF EXISTS novo_forbid_immutable_clinical_mutation();
"""


def add_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table, name, definition in COMPOSITE_FKS:
            cursor.execute(f'ALTER TABLE {table} ADD CONSTRAINT {name} {definition};')
        cursor.execute(IMMUTABILITY_TRIGGERS_SQL)
        for table in CLINICAL_TABLES:
            cursor.execute(build_enable_rls_sql(table))

        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [RUNTIME_ROLE])
        if cursor.fetchone() is not None:
            for table in APPEND_ONLY_TABLES:
                cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                cursor.execute(f'GRANT SELECT, INSERT ON {table} TO {RUNTIME_ROLE};')
            for table in UPDATABLE_TABLES:
                cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                cursor.execute(f'GRANT SELECT, INSERT, UPDATE ON {table} TO {RUNTIME_ROLE};')
            for table in DRAFT_DELETABLE_TABLES:
                cursor.execute(f'REVOKE ALL ON {table} FROM {RUNTIME_ROLE};')
                cursor.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {RUNTIME_ROLE};')


def drop_integrity_and_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for table in reversed(CLINICAL_TABLES):
            cursor.execute(build_disable_rls_sql(table))
        cursor.execute(DROP_TRIGGERS_SQL)
        for table, name, _ in reversed(COMPOSITE_FKS):
            cursor.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name};')


class Migration(migrations.Migration):
    dependencies = [
        ('clinical', '0001_initial'),
        ('accounts', '0001_initial'),
        ('documents', '0001_initial'),
        ('patients', '0002_postgres_integrity_rls'),
        ('practitioners', '0002_postgres_integrity_rls'),
        ('scheduling', '0002_postgres_integrity_rls'),
    ]

    operations = [
        migrations.RunPython(add_integrity_and_rls, drop_integrity_and_rls),
    ]
