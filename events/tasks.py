from celery import shared_task

from .services import dispatch_outbox_batch_sync


@shared_task(name='events.dispatch_outbox_batch')
def dispatch_outbox_batch(batch_size: int = 50, lease_seconds: int = 60, max_attempts: int = 5):
    return dispatch_outbox_batch_sync(
        batch_size=batch_size,
        lease_seconds=lease_seconds,
        max_attempts=max_attempts,
    )
