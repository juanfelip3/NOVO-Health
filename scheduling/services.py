from django.db import IntegrityError, transaction
from django.db.models import Q

from audit.models import AuditEvent
from audit.services import record_audit_event
from practitioners.models import Practitioner
from practitioners.services import is_practitioner_authorized_for_service

from .models import Appointment, ScheduleBlock


class ScheduleConflictError(ValueError):
    pass


class ScheduleRuleError(ValueError):
    pass


def _validate_slot_rules(
    *,
    tenant,
    practitioner: Practitioner,
    service,
    starts_at,
    ends_at,
    exclude_appointment_id=None,
) -> None:
    if ends_at <= starts_at:
        raise ScheduleRuleError('La hora de fin debe ser posterior a la hora de inicio.')

    if not is_practitioner_authorized_for_service(
        tenant_id=tenant.id,
        practitioner_id=practitioner.id,
        service_id=service.id,
        on_date=starts_at.date(),
    ):
        raise ScheduleRuleError(
            'El profesional no está activo o no cuenta con asignación vigente para este servicio.'
        )

    # 1. Bloqueos activos del profesional en ese rango (general o de ese servicio)
    has_blocking = (
        ScheduleBlock.objects.filter(
            tenant=tenant,
            practitioner=practitioner,
            kind=ScheduleBlock.Kind.BLOCKED,
            status=ScheduleBlock.Status.ACTIVE,
            starts_at__lt=ends_at,
            ends_at__gt=starts_at,
        )
        .filter(Q(service__isnull=True) | Q(service=service))
        .exists()
    )
    if has_blocking:
        raise ScheduleConflictError('El horario solicitado se superpone con un bloqueo de agenda.')

    # 2. Si existen bloques de disponibilidad activos para ese profesional ese día, exigir encaje
    day_available_blocks = ScheduleBlock.objects.filter(
        tenant=tenant,
        practitioner=practitioner,
        kind=ScheduleBlock.Kind.AVAILABLE,
        status=ScheduleBlock.Status.ACTIVE,
        starts_at__date=starts_at.date(),
    ).filter(Q(service__isnull=True) | Q(service=service))
    if day_available_blocks.exists():
        fits_available = day_available_blocks.filter(
            starts_at__lte=starts_at,
            ends_at__gte=ends_at,
        ).exists()
        if not fits_available:
            raise ScheduleConflictError(
                'El horario solicitado está fuera de los bloques de disponibilidad del profesional.'
            )

    # 3. Conflictos con otras citas activas (refuerza GiST y cubre SQLite)
    overlapping = Appointment.objects.filter(
        tenant=tenant,
        practitioner=practitioner,
        status__in=Appointment.ACTIVE_STATUSES,
        starts_at__lt=ends_at,
        ends_at__gt=starts_at,
    )
    if exclude_appointment_id is not None:
        overlapping = overlapping.exclude(pk=exclude_appointment_id)
    if overlapping.exists():
        raise ScheduleConflictError(
            'Ya existe una cita activa para este profesional en el horario solicitado.'
        )


@transaction.atomic
def book_appointment(
    *,
    tenant,
    actor_membership,
    patient,
    practitioner,
    service,
    starts_at,
    ends_at,
    reason: str | None = None,
    request=None,
) -> Appointment:
    # Lock pesimista por profesional para serializar reservas concurrentes (DB-05)
    locked_practitioner = Practitioner.objects.select_for_update().get(
        pk=practitioner.id, tenant=tenant
    )
    _validate_slot_rules(
        tenant=tenant,
        practitioner=locked_practitioner,
        service=service,
        starts_at=starts_at,
        ends_at=ends_at,
    )

    try:
        appointment = Appointment.objects.create(
            tenant=tenant,
            patient=patient,
            practitioner=locked_practitioner,
            service=service,
            starts_at=starts_at,
            ends_at=ends_at,
            status=Appointment.Status.SCHEDULED,
            reason=reason,
        )
    except IntegrityError as exc:
        raise ScheduleConflictError(
            'Conflicto concurrente de horario para el profesional.'
        ) from exc

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='appointment.create',
        target_type='appointment',
        target_id=appointment.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'patient_id': str(patient.id),
            'practitioner_id': str(locked_practitioner.id),
            'service_id': str(service.id),
        },
        request=request,
    )
    return appointment


@transaction.atomic
def reschedule_appointment(
    *,
    appointment: Appointment,
    actor_membership,
    starts_at,
    ends_at,
    reason: str | None = None,
    request=None,
) -> Appointment:
    if appointment.status != Appointment.Status.SCHEDULED:
        raise ScheduleRuleError('Solo pueden reprogramarse citas en estado scheduled.')

    locked_practitioner = Practitioner.objects.select_for_update().get(
        pk=appointment.practitioner_id, tenant_id=appointment.tenant_id
    )
    _validate_slot_rules(
        tenant=appointment.tenant,
        practitioner=locked_practitioner,
        service=appointment.service,
        starts_at=starts_at,
        ends_at=ends_at,
        exclude_appointment_id=appointment.id,
    )

    previous_start = appointment.starts_at.isoformat()
    appointment.starts_at = starts_at
    appointment.ends_at = ends_at
    if reason is not None:
        appointment.reason = reason

    try:
        appointment.save()
    except IntegrityError as exc:
        raise ScheduleConflictError(
            'Conflicto concurrente de horario al reprogramar la cita.'
        ) from exc

    record_audit_event(
        tenant=appointment.tenant,
        actor=actor_membership,
        action='appointment.reschedule',
        target_type='appointment',
        target_id=appointment.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'previous_start': previous_start, 'new_start': starts_at.isoformat()},
        request=request,
    )
    return appointment
