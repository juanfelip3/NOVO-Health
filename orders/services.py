from django.db import IntegrityError, transaction
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.services import enqueue_outbox_event

from .models import Dispensation, MedicalOrder, OrderItem, ServiceDelivery


class OrderRuleError(ValueError):
    """Violación de regla de negocio en órdenes o prestaciones (HTTP 400)."""


class OrderConflictError(ValueError):
    """Duplicidad o conflicto de estado/reverso (HTTP 409)."""


@transaction.atomic
def issue_medical_order(*, order: MedicalOrder, actor_membership, request=None) -> MedicalOrder:
    locked = MedicalOrder.objects.select_for_update().get(pk=order.pk)
    if locked.status != MedicalOrder.Status.DRAFT:
        raise OrderConflictError('Solo pueden emitirse órdenes en estado draft.')
    if not locked.items.filter(status=OrderItem.Status.ACTIVE).exists():
        raise OrderRuleError('La orden médica debe contener al menos una línea activa antes de emitirse.')

    now = timezone.now()
    locked.status = MedicalOrder.Status.ISSUED
    locked.issued_at = now
    locked.save()

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='medical_order.issue',
        target_type='medical_order',
        target_id=locked.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'encounter_id': str(locked.encounter_id),
            'items_count': locked.items.count(),
        },
        request=request,
    )
    enqueue_outbox_event(
        tenant=locked.tenant,
        event_type='orders.medical_order.issued',
        aggregate_type='medical_order',
        aggregate_id=locked.id,
        payload={
            'order_id': str(locked.id),
            'encounter_id': str(locked.encounter_id),
            'patient_id': str(locked.encounter.patient_id),
        },
    )
    return locked


@transaction.atomic
def cancel_medical_order(
    *,
    order: MedicalOrder,
    actor_membership,
    reason: str,
    request=None,
) -> MedicalOrder:
    locked = MedicalOrder.objects.select_for_update().get(pk=order.pk)
    if locked.status not in (MedicalOrder.Status.DRAFT, MedicalOrder.Status.ISSUED):
        raise OrderConflictError('Solo pueden cancelarse órdenes en estado draft o issued.')
    cleaned_reason = (reason or '').strip()
    if not cleaned_reason:
        raise OrderRuleError('La cancelación de una orden requiere motivo (DB-09).')

    now = timezone.now()
    locked.status = MedicalOrder.Status.CANCELLED
    locked.cancelled_at = now
    locked.cancelled_by = actor_membership
    locked.cancellation_reason = cleaned_reason
    locked.save()

    for item in locked.items.filter(status=OrderItem.Status.ACTIVE):
        item.status = OrderItem.Status.CANCELLED
        item.save()

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='medical_order.cancel',
        target_type='medical_order',
        target_id=locked.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'encounter_id': str(locked.encounter_id)},
        request=request,
    )
    return locked


@transaction.atomic
def supersede_medical_order(
    *,
    order: MedicalOrder,
    actor_membership,
    author,
    request=None,
) -> MedicalOrder:
    locked = MedicalOrder.objects.select_for_update().select_related('encounter').get(pk=order.pk)
    if locked.status != MedicalOrder.Status.ISSUED:
        raise OrderConflictError('Solo puede sustituirse una orden en estado issued (DB-09).')

    locked.status = MedicalOrder.Status.SUPERSEDED
    locked.save()

    replacement = MedicalOrder.objects.create(
        tenant=locked.tenant,
        encounter=locked.encounter,
        author=author,
        previous_order=locked,
        status=MedicalOrder.Status.DRAFT,
    )
    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='medical_order.supersede',
        target_type='medical_order',
        target_id=replacement.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'previous_order_id': str(locked.id)},
        request=request,
    )
    return replacement


@transaction.atomic
def record_service_delivery(*, tenant, actor_membership, data: dict, request=None) -> ServiceDelivery:
    ext_key = (data.get('external_event_key') or '').strip() or None
    source = data['source']
    if ext_key and ServiceDelivery.objects.filter(
        tenant=tenant, source=source, external_event_key=ext_key
    ).exists():
        raise OrderConflictError(
            f'Ya existe una prestación registrada para la fuente "{source.external_namespace}" '
            f'con external_event_key="{ext_key}" (DB-10).'
        )

    try:
        delivery = ServiceDelivery.objects.create(
            tenant=tenant,
            encounter=data.get('encounter'),
            patient=data['patient'],
            order_item=data.get('order_item'),
            code=data['code'],
            quantity=data['quantity'],
            unit_code=data['unit_code'],
            performed_at=data.get('performed_at') or timezone.now(),
            source=source,
            evidence=data.get('evidence'),
            status=data.get('status', ServiceDelivery.Status.CONFIRMED),
            recorded_at=timezone.now(),
            recorded_by=actor_membership,
            external_event_key=ext_key,
        )
    except IntegrityError as exc:
        raise OrderConflictError(
            'Evento de prestación duplicado para esta fuente y clave externa (DB-10).'
        ) from exc

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='service_delivery.create',
        target_type='service_delivery',
        target_id=delivery.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'patient_id': str(delivery.patient_id),
            'code': delivery.code.code,
            'status': delivery.status,
        },
        request=request,
    )
    enqueue_outbox_event(
        tenant=tenant,
        event_type='orders.service_delivery.recorded',
        aggregate_type='service_delivery',
        aggregate_id=delivery.id,
        payload={
            'service_delivery_id': str(delivery.id),
            'patient_id': str(delivery.patient_id),
            'order_item_id': str(delivery.order_item_id) if delivery.order_item_id else None,
            'status': delivery.status,
        },
    )
    return delivery


@transaction.atomic
def reverse_service_delivery(
    *,
    delivery: ServiceDelivery,
    actor_membership,
    request=None,
) -> ServiceDelivery:
    locked = ServiceDelivery.objects.select_for_update().get(pk=delivery.pk)
    if locked.reverses_id is not None:
        raise OrderRuleError('No puede reversarse un registro que ya es un reverso (DB-11).')
    if locked.status != ServiceDelivery.Status.CONFIRMED:
        raise OrderConflictError('Solo puede reversarse una prestación confirmada no reversada (DB-11).')
    if ServiceDelivery.objects.filter(tenant=locked.tenant, reverses=locked).exists():
        raise OrderConflictError('Esta prestación ya cuenta con un reverso efectivo (DB-11).')

    now = timezone.now()
    try:
        reversal = ServiceDelivery.objects.create(
            tenant=locked.tenant,
            encounter=locked.encounter,
            patient=locked.patient,
            order_item=locked.order_item,
            code=locked.code,
            quantity=locked.quantity,
            unit_code=locked.unit_code,
            performed_at=now,
            source=locked.source,
            evidence=locked.evidence,
            status=ServiceDelivery.Status.REVERSED,
            recorded_at=now,
            recorded_by=actor_membership,
            reverses=locked,
        )
    except IntegrityError as exc:
        raise OrderConflictError('Ya existe un reverso efectivo para esta prestación (DB-11).') from exc

    locked.status = ServiceDelivery.Status.REVERSED
    locked.save(update_fields=['status'])

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='service_delivery.reverse',
        target_type='service_delivery',
        target_id=reversal.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'reverses_id': str(locked.id)},
        request=request,
    )
    enqueue_outbox_event(
        tenant=locked.tenant,
        event_type='orders.service_delivery.reversed',
        aggregate_type='service_delivery',
        aggregate_id=reversal.id,
        payload={'reversal_id': str(reversal.id), 'original_id': str(locked.id)},
    )
    return reversal


@transaction.atomic
def record_dispensation(*, tenant, actor_membership, data: dict, request=None) -> Dispensation:
    ext_key = (data.get('external_event_key') or '').strip() or None
    source = data['source']
    if ext_key and Dispensation.objects.filter(
        tenant=tenant, source=source, external_event_key=ext_key
    ).exists():
        raise OrderConflictError(
            f'Ya existe una dispensación registrada para la fuente "{source.external_namespace}" '
            f'con external_event_key="{ext_key}" (DB-10).'
        )

    try:
        disp = Dispensation.objects.create(
            tenant=tenant,
            order_item=data['order_item'],
            source=source,
            quantity=data['quantity'],
            unit_code=data['unit_code'],
            dispensed_at=data.get('dispensed_at') or timezone.now(),
            lot_ref=data.get('lot_ref'),
            evidence=data.get('evidence'),
            status=data.get('status', Dispensation.Status.CONFIRMED),
            recorded_at=timezone.now(),
            recorded_by=actor_membership,
            external_event_key=ext_key,
            patient=data['patient'],
            medication_code=data['medication_code'],
        )
    except IntegrityError as exc:
        raise OrderConflictError(
            'Evento de dispensación duplicado para esta fuente y clave externa (DB-10).'
        ) from exc

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='dispensation.create',
        target_type='dispensation',
        target_id=disp.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'patient_id': str(disp.patient_id),
            'medication_code': disp.medication_code.code,
            'status': disp.status,
        },
        request=request,
    )
    enqueue_outbox_event(
        tenant=tenant,
        event_type='orders.dispensation.recorded',
        aggregate_type='dispensation',
        aggregate_id=disp.id,
        payload={
            'dispensation_id': str(disp.id),
            'patient_id': str(disp.patient_id),
            'order_item_id': str(disp.order_item_id),
            'status': disp.status,
        },
    )
    return disp


@transaction.atomic
def reverse_dispensation(
    *,
    dispensation: Dispensation,
    actor_membership,
    request=None,
) -> Dispensation:
    locked = Dispensation.objects.select_for_update().get(pk=dispensation.pk)
    if locked.reverses_id is not None:
        raise OrderRuleError('No puede reversarse un registro que ya es un reverso (DB-11).')
    if locked.status != Dispensation.Status.CONFIRMED:
        raise OrderConflictError(
            'Solo puede reversarse una dispensación confirmada no reversada (DB-11).'
        )
    if Dispensation.objects.filter(tenant=locked.tenant, reverses=locked).exists():
        raise OrderConflictError('Esta dispensación ya cuenta con un reverso efectivo (DB-11).')

    now = timezone.now()
    try:
        reversal = Dispensation.objects.create(
            tenant=locked.tenant,
            order_item=locked.order_item,
            source=locked.source,
            quantity=locked.quantity,
            unit_code=locked.unit_code,
            dispensed_at=now,
            lot_ref=locked.lot_ref,
            evidence=locked.evidence,
            status=Dispensation.Status.REVERSED,
            recorded_at=now,
            recorded_by=actor_membership,
            reverses=locked,
            patient=locked.patient,
            medication_code=locked.medication_code,
        )
    except IntegrityError as exc:
        raise OrderConflictError('Ya existe un reverso efectivo para esta dispensación (DB-11).') from exc

    locked.status = Dispensation.Status.REVERSED
    locked.save(update_fields=['status'])

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='dispensation.reverse',
        target_type='dispensation',
        target_id=reversal.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'reverses_id': str(locked.id)},
        request=request,
    )
    enqueue_outbox_event(
        tenant=locked.tenant,
        event_type='orders.dispensation.reversed',
        aggregate_type='dispensation',
        aggregate_id=reversal.id,
        payload={'reversal_id': str(reversal.id), 'original_id': str(locked.id)},
    )
    return reversal
