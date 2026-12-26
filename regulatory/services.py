import json

from django.db import IntegrityError, transaction
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from billing.models import BillingAdjustment, Invoice
from clinical.models import Diagnosis, Encounter
from documents.models import Document
from documents.storage import store_private_document
from events.services import enqueue_outbox_event
from orders.models import Dispensation
from patients.models import Patient, PatientIdentifier

from .models import (
    IntegrationConfig,
    IntegrationOperation,
    RdaDocument,
    RegulatoryRelease,
    RipsDocument,
    ValidationResult,
    ValidationRule,
    ValidationRun,
)


class RegulatoryRuleError(ValueError):
    """Error de regla normativa o de validación (HTTP 400)."""


class RegulatoryConflictError(ValueError):
    """Conflicto de idempotencia o estado incierto (HTTP 409)."""


def _canonical_json_bytes(payload: dict) -> bytes:
    return (json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False) + '\n').encode(
        'utf-8'
    )


@transaction.atomic
def generate_rips_document(
    *,
    tenant,
    actor_membership,
    release: RegulatoryRelease,
    invoice: Invoice | None = None,
    adjustment: BillingAdjustment | None = None,
    transaction_kind: str = 'fev_rips_ambulatory',
    previous: RipsDocument | None = None,
    request=None,
) -> RipsDocument:
    if release.standard != RegulatoryRelease.Standard.RIPS:
        raise RegulatoryRuleError('Debe seleccionar un release normativo de estándar RIPS (DB-17).')
    if release.status != RegulatoryRelease.Status.APPROVED:
        raise RegulatoryRuleError('El release RIPS debe estar aprobado antes de generar artefactos.')

    payload = {
        'conceptual_schema': 'novo.rips.fev.v1',
        'release_version': release.version,
        'norm_ref': release.norm_ref,
        'transaction_kind': transaction_kind,
        'cuv': None,  # Nunca fabricar CUV localmente (DB-17)
        'numDocumentoIdObligado': tenant.tax_id,
        'numFactura': invoice.invoice_number if invoice else None,
        'tipoNota': adjustment.adjustment_type if adjustment else None,
        'numNota': adjustment.external_number if adjustment else None,
        'usuarios': [],
    }

    if invoice is not None:
        items = list(invoice.items.select_related('code', 'patient').all())
        by_patient: dict[str, dict] = {}
        for idx, it in enumerate(items, start=1):
            p_key = str(it.patient_id) if it.patient_id else 'SIN_PACIENTE'
            if p_key not in by_patient:
                ident = (
                    PatientIdentifier.objects.filter(
                        tenant=tenant, patient_id=it.patient_id, valid_to__isnull=True
                    ).first()
                    if it.patient_id
                    else None
                )
                by_patient[p_key] = {
                    'tipoDocumentoIdentificacion': ident.id_type if ident else None,
                    'numDocumentoIdentificacion': ident.id_value if ident else None,
                    'servicios': {'procedimientos': []},
                }
            by_patient[p_key]['servicios']['procedimientos'].append(
                {
                    'consecutivo': idx,
                    'codProcedimiento': it.code.code,
                    'cantidad': str(it.quantity),
                    'vrServicio': str(it.net_amount),
                }
            )
        payload['usuarios'] = list(by_patient.values())

    raw_bytes = _canonical_json_bytes(payload)
    stored = store_private_document(
        tenant_id=tenant.id,
        data=raw_bytes,
        filename=f'rips_{invoice.invoice_number if invoice and invoice.invoice_number else "sin_factura"}.json',
        declared_content_type='application/json',
    )
    json_doc = Document.objects.create(
        tenant=tenant,
        storage_key=stored.storage_key,
        original_filename=stored.original_filename,
        media_type=stored.media_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        classification=Document.Classification.REGULATORY,
        previous_version=previous.json_document if previous else None,
    )
    rips_doc = RipsDocument.objects.create(
        tenant=tenant,
        invoice=invoice,
        adjustment=adjustment,
        release=release,
        json_document=json_doc,
        fev_document=invoice.xml_document if invoice else None,
        previous=previous,
        transaction_kind=transaction_kind,
        status=RipsDocument.Status.GENERATED,
    )
    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='rips_document.generate',
        target_type='rips_document',
        target_id=rips_doc.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'release_version': release.version, 'invoice_id': str(invoice.id) if invoice else None},
        request=request,
    )
    return rips_doc


@transaction.atomic
def prevalidate_rips_document(
    *,
    tenant,
    actor_membership,
    rips_doc: RipsDocument,
    request=None,
) -> ValidationRun:
    now = timezone.now()
    run = ValidationRun.objects.create(
        tenant=tenant,
        rips=rips_doc,
        release=rips_doc.release,
        origin=ValidationRun.Origin.LOCAL,
        engine_version=f'novo-rips-prevalidator-{rips_doc.release.version}',
        started_at=now,
        status=ValidationRun.Status.RUNNING,
    )

    rules_by_code = {
        r.rule_code: r for r in ValidationRule.objects.filter(release=rips_doc.release)
    }
    findings: list[tuple[str, str, str, str]] = []

    if rips_doc.invoice is not None:
        if rips_doc.invoice.status == Invoice.Status.DRAFT:
            findings.append(
                (
                    'RIPS_INV_DRAFT',
                    'error',
                    'numFactura',
                    'La factura asociada aún está en borrador; debe emitirse antes de enviar RIPS.',
                )
            )
        if not rips_doc.invoice.items.exists():
            findings.append(
                ('RIPS_INV_EMPTY', 'error', 'usuarios', 'La factura no contiene conceptos liquidados.')
            )
        for idx, it in enumerate(rips_doc.invoice.items.all()):
            if it.patient_id is None:
                findings.append(
                    (
                        'RIPS_MISSING_PATIENT',
                        'warning',
                        f'usuarios[{idx}]',
                        'Concepto sin paciente individual asociado; verificar si aplica excepción.',
                    )
                )

    for code, severity, path, message in findings:
        ValidationResult.objects.create(
            tenant=tenant,
            run=run,
            rule=rules_by_code.get(code),
            rule_code=code,
            severity=severity,
            path=path,
            message=message,
            evaluated_at=now,
        )

    has_errors = any(sev == 'error' for _, sev, _, _ in findings)
    run.status = ValidationRun.Status.REJECTED if has_errors else ValidationRun.Status.PASSED
    run.finished_at = timezone.now()
    run.save()

    rips_doc.status = RipsDocument.Status.REJECTED if has_errors else RipsDocument.Status.PREVALIDATED
    rips_doc.save(update_fields=['status', 'updated_at'])

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='rips_document.prevalidate',
        target_type='validation_run',
        target_id=run.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'rips_id': str(rips_doc.id), 'status': run.status, 'findings_count': len(findings)},
        request=request,
    )
    return run


@transaction.atomic
def generate_rda_document(
    *,
    tenant,
    actor_membership,
    release: RegulatoryRelease,
    patient: Patient,
    kind: str,
    encounter: Encounter | None = None,
    dispensation: Dispensation | None = None,
    previous: RdaDocument | None = None,
    request=None,
) -> RdaDocument:
    if release.standard != RegulatoryRelease.Standard.FHIR:
        raise RegulatoryRuleError('Debe seleccionar un release normativo de estándar FHIR (DB-18).')
    if release.status != RegulatoryRelease.Status.APPROVED:
        raise RegulatoryRuleError('El release FHIR debe estar aprobado antes de generar un RDA.')
    if encounter is not None and encounter.patient_id != patient.id:
        raise RegulatoryRuleError('La atención corresponde a otro paciente (DB-18).')
    if dispensation is not None and dispensation.patient_id != patient.id:
        raise RegulatoryRuleError('La dispensación corresponde a otro paciente (DB-18).')
    if kind == RdaDocument.Kind.OUTPATIENT and encounter is None:
        raise RegulatoryRuleError('Un RDA ambulatorio requiere una atención clínica (DB-18).')
    if kind == RdaDocument.Kind.DISPENSING and dispensation is None:
        raise RegulatoryRuleError('Un RDA de dispensación requiere una dispensación confirmada (DB-18).')

    entries = [
        {
            'resource': {
                'resourceType': 'Patient',
                'id': str(patient.id),
                'name': [{'family': patient.family_names, 'given': [patient.given_names]}],
                'birthDate': patient.birth_date.isoformat() if patient.birth_date else None,
            }
        }
    ]
    if encounter is not None:
        diagnoses = list(
            Diagnosis.objects.select_related('code').filter(tenant=tenant, encounter=encounter)
        )
        entries.append(
            {
                'resource': {
                    'resourceType': 'Encounter',
                    'id': str(encounter.id),
                    'status': 'finished' if encounter.status == Encounter.Status.CLOSED else 'in-progress',
                    'period': {
                        'start': encounter.started_at.isoformat(),
                        'end': encounter.ended_at.isoformat() if encounter.ended_at else None,
                    },
                }
            }
        )
        for dx in diagnoses:
            entries.append(
                {
                    'resource': {
                        'resourceType': 'Condition',
                        'id': str(dx.id),
                        'code': {
                            'coding': [
                                {
                                    'system': 'http://hl7.org/fhir/sid/icd-10',
                                    'code': dx.code.code,
                                    'display': dx.code.label,
                                }
                            ]
                        },
                    }
                }
            )
    if dispensation is not None:
        entries.append(
            {
                'resource': {
                    'resourceType': 'MedicationDispense',
                    'id': str(dispensation.id),
                    'status': 'completed' if dispensation.status == Dispensation.Status.CONFIRMED else 'cancelled',
                    'medicationCodeableConcept': {
                        'coding': [
                            {
                                'code': dispensation.medication_code.code,
                                'display': dispensation.medication_code.label,
                            }
                        ]
                    },
                    'quantity': {'value': float(dispensation.quantity), 'unit': dispensation.unit_code},
                }
            }
        )

    bundle = {
        'resourceType': 'Bundle',
        'type': 'document',
        'meta': {'profile': [f'https://ihce.minsalud.gov.co/StructureDefinition/RDA-{kind}']},
        'timestamp': timezone.now().isoformat(),
        'entry': entries,
    }
    raw_bytes = _canonical_json_bytes(bundle)
    stored = store_private_document(
        tenant_id=tenant.id,
        data=raw_bytes,
        filename=f'rda_{kind}_{patient.id}.json',
        declared_content_type='application/json',
    )
    payload_doc = Document.objects.create(
        tenant=tenant,
        storage_key=stored.storage_key,
        original_filename=stored.original_filename,
        media_type=stored.media_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        classification=Document.Classification.REGULATORY,
        previous_version=previous.payload_document if previous else None,
    )
    rda_doc = RdaDocument.objects.create(
        tenant=tenant,
        patient=patient,
        encounter=encounter,
        dispensation=dispensation,
        release=release,
        kind=kind,
        payload_document=payload_doc,
        previous=previous,
        status=RdaDocument.Status.GENERATED,
    )
    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='rda_document.generate',
        target_type='rda_document',
        target_id=rda_doc.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'kind': kind, 'release_version': release.version, 'patient_id': str(patient.id)},
        request=request,
    )
    return rda_doc


@transaction.atomic
def prevalidate_rda_document(
    *,
    tenant,
    actor_membership,
    rda_doc: RdaDocument,
    request=None,
) -> ValidationRun:
    now = timezone.now()
    run = ValidationRun.objects.create(
        tenant=tenant,
        rda=rda_doc,
        release=rda_doc.release,
        origin=ValidationRun.Origin.LOCAL,
        engine_version=f'novo-fhir-prevalidator-{rda_doc.release.version}',
        started_at=now,
        status=ValidationRun.Status.RUNNING,
    )

    rules_by_code = {
        r.rule_code: r for r in ValidationRule.objects.filter(release=rda_doc.release)
    }
    findings: list[tuple[str, str, str, str]] = []

    if rda_doc.kind == RdaDocument.Kind.OUTPATIENT and rda_doc.encounter is not None:
        if rda_doc.encounter.status != Encounter.Status.CLOSED:
            findings.append(
                (
                    'RDA_ENC_NOT_CLOSED',
                    'error',
                    'Bundle.entry[Encounter].status',
                    'La atención clínica debe estar cerrada antes de transmitir un RDA ambulatorio.',
                )
            )
        if not Diagnosis.objects.filter(tenant=tenant, encounter=rda_doc.encounter).exists():
            findings.append(
                (
                    'RDA_MISSING_CONDITION',
                    'error',
                    'Bundle.entry[Condition]',
                    'La atención no posee diagnóstico CIE-10 codificado para el perfil RDA.',
                )
            )
    if (
        rda_doc.kind == RdaDocument.Kind.DISPENSING
        and rda_doc.dispensation is not None
        and rda_doc.dispensation.status != Dispensation.Status.CONFIRMED
    ):
            findings.append(
                (
                    'RDA_DISP_NOT_CONFIRMED',
                    'error',
                    'Bundle.entry[MedicationDispense].status',
                    'Solo pueden transmitirse dispensaciones confirmadas.',
                )
            )

    for code, severity, path, message in findings:
        ValidationResult.objects.create(
            tenant=tenant,
            run=run,
            rule=rules_by_code.get(code),
            rule_code=code,
            severity=severity,
            path=path,
            message=message,
            evaluated_at=now,
        )

    has_errors = any(sev == 'error' for _, sev, _, _ in findings)
    run.status = ValidationRun.Status.REJECTED if has_errors else ValidationRun.Status.PASSED
    run.finished_at = timezone.now()
    run.save()

    rda_doc.status = RdaDocument.Status.INVALID if has_errors else RdaDocument.Status.READY
    rda_doc.save(update_fields=['status', 'updated_at'])

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='rda_document.prevalidate',
        target_type='validation_run',
        target_id=run.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'rda_id': str(rda_doc.id), 'status': run.status, 'findings_count': len(findings)},
        request=request,
    )
    return run


@transaction.atomic
def create_idempotent_operation(
    *,
    tenant,
    actor_membership,
    config: IntegrationConfig,
    operation_type: str,
    idempotency_key: str,
    request_document: Document | None = None,
    request=None,
) -> IntegrationOperation:
    """DB-25: garantiza operación única por (config, tipo, clave) y bloquea reenvío si estado incierto."""
    cleaned_type = (operation_type or '').strip().lower()
    cleaned_key = (idempotency_key or '').strip()

    existing = (
        IntegrationOperation.objects.select_for_update()
        .filter(
            tenant=tenant,
            config=config,
            operation_type=cleaned_type,
            idempotency_key=cleaned_key,
        )
        .first()
    )
    if existing is not None:
        if existing.status == IntegrationOperation.Status.UNCERTAIN:
            raise RegulatoryConflictError(
                'La operación previa se encuentra en estado uncertain; consulte/concilie el '
                'resultado remoto antes de emitir un nuevo envío (DB-25).'
            )
        raise RegulatoryConflictError(
            f'Ya existe una operación registrada con idempotency_key="{cleaned_key}" (DB-25).'
        )

    try:
        op = IntegrationOperation.objects.create(
            tenant=tenant,
            config=config,
            operation_type=cleaned_type,
            idempotency_key=cleaned_key,
            request_document=request_document,
            status=IntegrationOperation.Status.PENDING,
            next_attempt_at=timezone.now(),
        )
    except IntegrityError as exc:
        raise RegulatoryConflictError('Clave de idempotencia duplicada (DB-25).') from exc

    enqueue_outbox_event(
        tenant=tenant,
        event_type='regulatory.integration_operation.queued',
        aggregate_type='integration_operation',
        aggregate_id=op.id,
        payload={
            'operation_id': str(op.id),
            'adapter_key': config.adapter_key,
            'operation_type': op.operation_type,
        },
    )
    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='integration_operation.create',
        target_type='integration_operation',
        target_id=op.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'adapter_key': config.adapter_key, 'operation_type': op.operation_type},
        request=request,
    )
    return op
