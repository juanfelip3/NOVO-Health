from collections.abc import Callable
from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from audit.services import get_correlation_id
from tenants.rls import set_rls_tenant

from .models import InboxEvent, OutboxEvent

EventHandler = Callable[[OutboxEvent], None]
_CONSUMER_REGISTRY: dict[str, list[tuple[str, EventHandler]]] = {}


def register_event_consumer(event_type: str, consumer_key: str, handler: EventHandler) -> None:
    """Registra un consumidor idempotente para un tipo de evento de dominio."""
    entries = _CONSUMER_REGISTRY.setdefault(event_type, [])
    if not any(existing_key == consumer_key for existing_key, _ in entries):
        entries.append((consumer_key, handler))


def get_event_consumers(event_type: str) -> list[tuple[str, EventHandler]]:
    return list(_CONSUMER_REGISTRY.get(event_type, ()))


def enqueue_outbox_event(
    *,
    tenant,
    event_type: str,
    aggregate_type: str,
    aggregate_id,
    payload: dict | None = None,
    event_version: int = 1,
    aggregate_version: int | None = None,
    causation_id=None,
    request=None,
) -> OutboxEvent:
    """Inserta un evento durable en la misma transacción del agregado."""
    return OutboxEvent.objects.create(
        tenant=tenant,
        event_type=event_type,
        event_version=event_version,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        aggregate_version=aggregate_version,
        correlation_id=get_correlation_id(request),
        causation_id=causation_id,
        occurred_at=timezone.now(),
        payload=payload or {},
        publish_status=OutboxEvent.PublishStatus.PENDING,
    )


def claim_pending_outbox_events(
    *,
    batch_size: int = 50,
    lease_seconds: int = 60,
    now=None,
) -> list[OutboxEvent]:
    """Reclama un lote de eventos pendientes o con lease vencido usando bloqueo seguro."""
    current = now or timezone.now()
    lease_deadline = current + timedelta(seconds=lease_seconds)

    with transaction.atomic():
        qs = OutboxEvent.objects.filter(
            Q(publish_status=OutboxEvent.PublishStatus.PENDING)
            | Q(
                publish_status=OutboxEvent.PublishStatus.LEASED,
                lease_until__lte=current,
            )
        ).order_by('created_at')

        if connection.vendor == 'postgresql':
            qs = qs.select_for_update(skip_locked=True)

        claimed = list(qs[:batch_size])
        for event in claimed:
            event.publish_status = OutboxEvent.PublishStatus.LEASED
            event.lease_until = lease_deadline
            event.attempts += 1
            event.save(update_fields=['publish_status', 'lease_until', 'attempts', 'updated_at'])

    return claimed


def mark_outbox_published(event: OutboxEvent) -> OutboxEvent:
    event.publish_status = OutboxEvent.PublishStatus.PUBLISHED
    event.lease_until = None
    event.last_error = ''
    event.save(update_fields=['publish_status', 'lease_until', 'last_error', 'updated_at'])
    return event


def mark_outbox_failed(
    event: OutboxEvent,
    *,
    error_message: str,
    max_attempts: int = 5,
) -> OutboxEvent:
    event.last_error = (error_message or '')[:1000]
    event.lease_until = None
    if event.attempts >= max_attempts:
        event.publish_status = OutboxEvent.PublishStatus.DEAD
    else:
        event.publish_status = OutboxEvent.PublishStatus.PENDING
    event.save(update_fields=['publish_status', 'lease_until', 'last_error', 'updated_at'])
    return event


def consume_event_idempotently(
    *,
    event: OutboxEvent,
    consumer_key: str,
    handler: EventHandler,
) -> bool:
    """Ejecuta handler y registra InboxEvent en la misma transacción.

    Devuelve True si el evento se procesó por primera vez; False si ya había sido
    consumido previamente por ese `consumer_key`. Si el handler lanza excepción,
    hace rollback tanto del efecto local como de la marca en InboxEvent.
    """
    with transaction.atomic():
        set_rls_tenant(event.tenant_id, local=True)
        try:
            with transaction.atomic():
                InboxEvent.objects.create(
                    tenant_id=event.tenant_id,
                    event=event,
                    consumer_key=consumer_key,
                    processed_at=timezone.now(),
                )
        except IntegrityError:
            return False

        handler(event)
    return True


def dispatch_outbox_batch_sync(
    *,
    batch_size: int = 50,
    lease_seconds: int = 60,
    max_attempts: int = 5,
) -> dict[str, int]:
    """Despacha un lote de eventos reclamados a los consumidores registrados."""
    claimed = claim_pending_outbox_events(batch_size=batch_size, lease_seconds=lease_seconds)
    published = 0
    failed = 0

    for event in claimed:
        try:
            for consumer_key, handler in get_event_consumers(event.event_type):
                consume_event_idempotently(
                    event=event,
                    consumer_key=consumer_key,
                    handler=handler,
                )
            mark_outbox_published(event)
            published += 1
        except Exception as exc:  # noqa: BLE001 — dispatcher captura fallos de consumidores para reintento/dead-letter
            mark_outbox_failed(event, error_message=str(exc), max_attempts=max_attempts)
            failed += 1

    return {'claimed': len(claimed), 'published': published, 'failed': failed}
