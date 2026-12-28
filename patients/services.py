from dataclasses import dataclass

from django.db import transaction

from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import (
    Patient,
    PatientIdentifier,
    PatientIdentityCase,
    normalize_identifier_value,
)


@dataclass(frozen=True)
class PatientRegistrationResult:
    patient: Patient
    identifier: PatientIdentifier | None
    duplicate_case: PatientIdentityCase | None


@transaction.atomic
def register_patient(
    *,
    tenant,
    actor_membership,
    patient_data: dict,
    id_type: str | None = None,
    id_value: str | None = None,
    issuer: str = 'CO',
    request=None,
) -> PatientRegistrationResult:
    """Registra un paciente normalizando su documento.

    Si ya existe un identificador vigente en el mismo tenant, NO fusiona automáticamente:
    crea el registro candidato en estado `review`, abre un `PatientIdentityCase`
    y audita el hallazgo (DB-04 / HU-PAT-01).
    """
    normalized_type = (id_type or '').strip().upper()
    normalized_value = normalize_identifier_value(id_value or '')
    normalized_issuer = (issuer or 'CO').strip().upper()

    if normalized_type and normalized_value:
        existing_identifier = (
            PatientIdentifier.objects.select_related('patient')
            .filter(
                tenant=tenant,
                id_type=normalized_type,
                issuer=normalized_issuer,
                id_value=normalized_value,
                valid_to__isnull=True,
            )
            .first()
        )
        if existing_identifier is not None:
            candidate = Patient.objects.create(
                tenant=tenant,
                status=Patient.Status.REVIEW,
                **patient_data,
            )
            identity_case = PatientIdentityCase.objects.create(
                tenant=tenant,
                patient=existing_identifier.patient,
                candidate=candidate,
                status=PatientIdentityCase.Status.OPEN,
                decision_reason=(
                    f'Coincidencia de documento vigente ({normalized_type} {normalized_value}, '
                    f'emisor {normalized_issuer}). Requiere revisión manual sin fusión automática.'
                ),
            )
            record_audit_event(
                tenant=tenant,
                actor=actor_membership,
                action='patient.duplicate.detected',
                target_type='patient_identity_case',
                target_id=identity_case.id,
                outcome=AuditEvent.Outcome.DENIED,
                metadata={
                    'existing_patient_id': str(existing_identifier.patient_id),
                    'candidate_patient_id': str(candidate.id),
                    'id_type': normalized_type,
                },
                request=request,
            )
            return PatientRegistrationResult(
                patient=candidate,
                identifier=None,
                duplicate_case=identity_case,
            )

    patient = Patient.objects.create(
        tenant=tenant,
        status=Patient.Status.ACTIVE,
        **patient_data,
    )
    identifier = None
    if normalized_type and normalized_value:
        identifier = PatientIdentifier.objects.create(
            tenant=tenant,
            patient=patient,
            id_type=normalized_type,
            id_value=normalized_value,
            issuer=normalized_issuer,
        )

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='patient.create',
        target_type='patient',
        target_id=patient.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'has_identifier': identifier is not None},
        request=request,
    )
    return PatientRegistrationResult(
        patient=patient,
        identifier=identifier,
        duplicate_case=None,
    )
