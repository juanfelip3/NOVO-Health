import hashlib
import json

from django.db import transaction
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from documents.models import Document
from documents.storage import store_private_document
from events.services import enqueue_outbox_event
from practitioners.services import is_practitioner_authorized_for_service

from .models import (
    ClinicalAmendment,
    ClinicalHistory,
    ClinicalNote,
    Diagnosis,
    Encounter,
    EncounterSnapshot,
    MedicalRecord,
    Observation,
)

SNAPSHOT_SCHEMA_VERSION = 'novo.clinical.encounter_snapshot.v1'


class ClinicalRuleError(ValueError):
    """Error de regla clínica o de validación de negocio (HTTP 400)."""


class ClinicalConflictError(ValueError):
    """Conflicto de concurrencia o estado incompatible (HTTP 409)."""


def _canonical_json_bytes(payload: dict) -> bytes:
    return (json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False) + '\n').encode(
        'utf-8'
    )


def _compute_note_sha256(note: ClinicalNote, finalized_at) -> str:
    payload = {
        'note_id': str(note.id),
        'encounter_id': str(note.encounter_id),
        'template_id': str(note.template_id),
        'template_version': note.template.version,
        'author_id': str(note.author_id),
        'note_type': note.note_type,
        'version': note.version,
        'content': note.content,
        'finalized_at': finalized_at.isoformat(),
    }
    return hashlib.sha256(_canonical_json_bytes(payload)).hexdigest()


def _validate_note_against_template(note: ClinicalNote) -> None:
    schema = note.template.schema or {}
    required_fields = schema.get('required', [])
    if not isinstance(required_fields, list):
        return
    missing = [
        field
        for field in required_fields
        if field not in note.content or note.content[field] in (None, '', [])
    ]
    if missing:
        raise ClinicalRuleError(
            f'La nota "{note.note_type}" no cumple los campos obligatorios de la plantilla '
            f'"{note.template.name}": {", ".join(missing)}.'
        )


def _build_encounter_snapshot_payload(encounter: Encounter, snapshot_version: int) -> dict:
    notes = list(
        ClinicalNote.objects.select_related('template', 'author')
        .filter(tenant=encounter.tenant, encounter=encounter)
        .order_by('created_at', 'id')
    )
    observations = list(
        Observation.objects.select_related('code', 'author')
        .filter(tenant=encounter.tenant, encounter=encounter)
        .order_by('observed_at', 'id')
    )
    diagnoses = list(
        Diagnosis.objects.select_related('code__release', 'author')
        .filter(tenant=encounter.tenant, encounter=encounter)
        .order_by('diagnosis_role', 'recorded_at', 'id')
    )
    histories = list(
        ClinicalHistory.objects.select_related('code', 'recorded_by')
        .filter(tenant=encounter.tenant, encounter=encounter)
        .order_by('created_at', 'id')
    )
    amendments = list(
        ClinicalAmendment.objects.select_related('note', 'author')
        .filter(tenant=encounter.tenant, note__encounter=encounter)
        .order_by('recorded_at', 'id')
    )

    return {
        'schema_version': SNAPSHOT_SCHEMA_VERSION,
        'snapshot_version': snapshot_version,
        'encounter': {
            'id': str(encounter.id),
            'tenant_id': str(encounter.tenant_id),
            'record_id': str(encounter.record_id),
            'record_number': encounter.record.record_number,
            'patient_id': str(encounter.patient_id),
            'admission_id': str(encounter.admission_id) if encounter.admission_id else None,
            'practitioner_id': str(encounter.practitioner_id),
            'practitioner_name': encounter.practitioner.display_name,
            'service_id': str(encounter.service_id),
            'service_code': encounter.service.service_code,
            'started_at': encounter.started_at.isoformat(),
            'ended_at': encounter.ended_at.isoformat() if encounter.ended_at else None,
            'closed_at': encounter.closed_at.isoformat() if encounter.closed_at else None,
            'closed_by_id': str(encounter.closed_by_id) if encounter.closed_by_id else None,
            'clinical_context': encounter.clinical_context,
        },
        'notes': [
            {
                'id': str(n.id),
                'template_id': str(n.template_id),
                'template_name': n.template.name,
                'template_version': n.template.version,
                'author_id': str(n.author_id),
                'note_type': n.note_type,
                'version': n.version,
                'content': n.content,
                'finalized_at': n.finalized_at.isoformat() if n.finalized_at else None,
                'sha256': n.sha256,
            }
            for n in notes
        ],
        'observations': [
            {
                'id': str(o.id),
                'local_code': o.local_code,
                'catalog_code': o.code.code if o.code_id else None,
                'value_numeric': str(o.value_numeric) if o.value_numeric is not None else None,
                'value_text': o.value_text,
                'unit_code': o.unit_code,
                'observed_at': o.observed_at.isoformat(),
                'author_id': str(o.author_id),
            }
            for o in observations
        ],
        'diagnoses': [
            {
                'id': str(d.id),
                'code': d.code.code,
                'label': d.code.label,
                'catalog_key': d.code.release.catalog_key,
                'catalog_version': d.code.release.version,
                'diagnosis_role': d.diagnosis_role,
                'diagnosis_type': d.diagnosis_type,
                'author_id': str(d.author_id),
                'recorded_at': d.recorded_at.isoformat(),
            }
            for d in diagnoses
        ],
        'clinical_history': [
            {
                'id': str(h.id),
                'category': h.category,
                'code': h.code.code if h.code_id else None,
                'description': h.description,
                'status': h.status,
                'recorded_by_id': str(h.recorded_by_id),
                'previous_id': str(h.previous_id) if h.previous_id else None,
            }
            for h in histories
        ],
        'amendments': [
            {
                'id': str(a.id),
                'note_id': str(a.note_id),
                'author_id': str(a.author_id),
                'reason': a.reason,
                'content': a.content,
                'recorded_at': a.recorded_at.isoformat(),
                'snapshot_id': str(a.snapshot_id) if a.snapshot_id else None,
            }
            for a in amendments
        ],
    }


def _persist_snapshot_document(
    *,
    encounter: Encounter,
    snapshot_version: int,
    previous_snapshot: EncounterSnapshot | None,
) -> Document:
    payload = _build_encounter_snapshot_payload(encounter, snapshot_version)
    raw_bytes = _canonical_json_bytes(payload)
    stored = store_private_document(
        tenant_id=encounter.tenant_id,
        data=raw_bytes,
        filename=f'encounter_{encounter.id}_snapshot_v{snapshot_version}.json',
        declared_content_type='application/json',
    )
    return Document.objects.create(
        tenant=encounter.tenant,
        storage_key=stored.storage_key,
        original_filename=stored.original_filename,
        media_type=stored.media_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        classification=Document.Classification.CLINICAL,
        previous_version=previous_snapshot.document if previous_snapshot else None,
        legal_hold=True,
    )


@transaction.atomic
def get_or_create_medical_record(*, tenant, patient) -> MedicalRecord:
    existing = MedicalRecord.objects.filter(tenant=tenant, patient=patient).first()
    if existing is not None:
        return existing
    count = MedicalRecord.objects.filter(tenant=tenant).count() + 1
    record_number = f'HC-{count:06d}-{str(patient.id)[:6].upper()}'
    return MedicalRecord.objects.create(
        tenant=tenant,
        patient=patient,
        record_number=record_number,
    )


@transaction.atomic
def open_encounter(
    *,
    tenant,
    actor_membership,
    patient,
    practitioner,
    service,
    admission=None,
    record=None,
    started_at=None,
    clinical_context=None,
    request=None,
) -> Encounter:
    when = started_at or timezone.now()
    if not is_practitioner_authorized_for_service(
        tenant_id=tenant.id,
        practitioner_id=practitioner.id,
        service_id=service.id,
        on_date=when.date(),
    ):
        raise ClinicalRuleError(
            'El profesional no tiene asignación vigente para prestar este servicio.'
        )

    medical_record = record or get_or_create_medical_record(tenant=tenant, patient=patient)
    encounter = Encounter.objects.create(
        tenant=tenant,
        record=medical_record,
        admission=admission,
        patient=patient,
        practitioner=practitioner,
        service=service,
        started_at=when,
        status=Encounter.Status.IN_PROGRESS,
        clinical_context=clinical_context or {},
    )
    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='encounter.open',
        target_type='encounter',
        target_id=encounter.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'patient_id': str(patient.id),
            'practitioner_id': str(practitioner.id),
            'service_id': str(service.id),
        },
        request=request,
    )
    return encounter


@transaction.atomic
def close_encounter(
    *,
    encounter: Encounter,
    actor_membership,
    expected_version: int | None = None,
    ended_at=None,
    request=None,
) -> tuple[Encounter, EncounterSnapshot]:
    locked = (
        Encounter.objects.select_for_update()
        .select_related('tenant', 'record', 'practitioner', 'service')
        .get(pk=encounter.pk)
    )
    if expected_version is not None and locked.version != expected_version:
        raise ClinicalConflictError(
            f'Conflicto de versión al cerrar la atención (esperada {expected_version}, actual {locked.version}).'
        )
    if locked.status == Encounter.Status.CLOSED:
        raise ClinicalConflictError('La atención ya fue cerrada definitivamente.')
    if locked.status == Encounter.Status.CANCELLED:
        raise ClinicalRuleError('No puede cerrarse una atención cancelada.')

    notes = list(
        ClinicalNote.objects.select_for_update()
        .select_related('template')
        .filter(tenant=locked.tenant, encounter=locked)
        .order_by('created_at', 'id')
    )
    if not notes:
        raise ClinicalRuleError('Debe registrar al menos una nota clínica antes de cerrar la atención.')

    for note in notes:
        _validate_note_against_template(note)

    has_primary_dx = Diagnosis.objects.filter(
        tenant=locked.tenant,
        encounter=locked,
        diagnosis_role=Diagnosis.Role.PRIMARY,
    ).exists()
    if not has_primary_dx:
        raise ClinicalRuleError(
            'Debe registrar un diagnóstico principal CIE-10 antes de cerrar la atención.'
        )

    now = timezone.now()
    for note in notes:
        if note.finalized_at is None:
            note.finalized_at = now
            note.sha256 = _compute_note_sha256(note, now)
            note.save()

    locked.status = Encounter.Status.CLOSED
    locked.ended_at = ended_at or locked.ended_at or now
    locked.closed_by = actor_membership
    locked.closed_at = now
    locked.version = locked.version + 1
    locked.save()

    doc = _persist_snapshot_document(
        encounter=locked,
        snapshot_version=1,
        previous_snapshot=None,
    )
    snapshot = EncounterSnapshot.objects.create(
        tenant=locked.tenant,
        encounter=locked,
        version=1,
        document=doc,
        finalized_by=actor_membership,
        finalized_at=now,
        schema_version=SNAPSHOT_SCHEMA_VERSION,
        previous=None,
    )

    MedicalRecord.objects.filter(pk=locked.record_id).update(last_attention_at=now)

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='encounter.close',
        target_type='encounter',
        target_id=locked.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'snapshot_id': str(snapshot.id),
            'snapshot_version': snapshot.version,
            'document_id': str(doc.id),
            'document_sha256': doc.sha256,
        },
        request=request,
    )
    enqueue_outbox_event(
        tenant=locked.tenant,
        event_type='clinical.encounter.closed',
        aggregate_type='encounter',
        aggregate_id=locked.id,
        payload={
            'encounter_id': str(locked.id),
            'patient_id': str(locked.patient_id),
            'snapshot_id': str(snapshot.id),
            'snapshot_version': snapshot.version,
        },
    )
    return locked, snapshot


@transaction.atomic
def create_clinical_amendment(
    *,
    tenant,
    actor_membership,
    note: ClinicalNote,
    author,
    reason: str,
    content: dict,
    snapshot: EncounterSnapshot | None = None,
    request=None,
) -> tuple[ClinicalAmendment, EncounterSnapshot]:
    locked_encounter = (
        Encounter.objects.select_for_update()
        .select_related('tenant', 'record', 'practitioner', 'service')
        .get(pk=note.encounter_id)
    )
    if note.finalized_at is None or locked_encounter.status != Encounter.Status.CLOSED:
        raise ClinicalRuleError(
            'Solo pueden registrarse adendas sobre notas definitivas de una atención cerrada.'
        )

    latest_snapshot = (
        EncounterSnapshot.objects.select_for_update()
        .select_related('document')
        .filter(tenant=tenant, encounter=locked_encounter)
        .order_by('-version')
        .first()
    )
    if latest_snapshot is None:
        raise ClinicalRuleError('La atención cerrada no posee un snapshot inicial íntegro.')

    referenced_snapshot = snapshot if snapshot is not None else latest_snapshot
    if referenced_snapshot.encounter_id != locked_encounter.id:
        raise ClinicalRuleError(
            'La adenda no puede referenciar un snapshot de otra atención (DB-08).'
        )

    now = timezone.now()
    amendment = ClinicalAmendment.objects.create(
        tenant=tenant,
        note=note,
        author=author,
        reason=reason,
        content=content,
        recorded_at=now,
        snapshot=referenced_snapshot,
    )

    next_version = latest_snapshot.version + 1
    doc = _persist_snapshot_document(
        encounter=locked_encounter,
        snapshot_version=next_version,
        previous_snapshot=latest_snapshot,
    )
    new_snapshot = EncounterSnapshot.objects.create(
        tenant=tenant,
        encounter=locked_encounter,
        version=next_version,
        document=doc,
        finalized_by=actor_membership,
        finalized_at=now,
        schema_version=SNAPSHOT_SCHEMA_VERSION,
        previous=latest_snapshot,
    )

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='clinical_amendment.create',
        target_type='clinical_amendment',
        target_id=amendment.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'encounter_id': str(locked_encounter.id),
            'note_id': str(note.id),
            'new_snapshot_id': str(new_snapshot.id),
            'new_snapshot_version': new_snapshot.version,
        },
        request=request,
    )
    enqueue_outbox_event(
        tenant=tenant,
        event_type='clinical.encounter.amended',
        aggregate_type='encounter',
        aggregate_id=locked_encounter.id,
        payload={
            'encounter_id': str(locked_encounter.id),
            'amendment_id': str(amendment.id),
            'snapshot_id': str(new_snapshot.id),
            'snapshot_version': new_snapshot.version,
        },
    )
    return amendment, new_snapshot
