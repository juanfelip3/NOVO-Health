import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class OutboxEvent(models.Model):
    class PublishStatus(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        LEASED = 'leased', 'Reclamado'
        PUBLISHED = 'published', 'Publicado'
        DEAD = 'dead', 'Fallo permanente'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='outbox_events',
    )
    event_type = models.CharField(max_length=80)
    event_version = models.PositiveIntegerField(default=1)
    aggregate_type = models.CharField(max_length=50)
    aggregate_id = models.UUIDField()
    aggregate_version = models.PositiveIntegerField(null=True, blank=True)
    correlation_id = models.UUIDField(default=uuid.uuid4)
    causation_id = models.UUIDField(null=True, blank=True)
    occurred_at = models.DateTimeField(default=timezone.now)
    payload = models.JSONField(default=dict, blank=True)
    publish_status = models.CharField(
        max_length=20,
        choices=PublishStatus.choices,
        default=PublishStatus.PENDING,
    )
    lease_until = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'outbox_event'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['publish_status', 'lease_until', 'created_at'],
                name='idx_outbox_dispatch',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_outbox_event_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(event_version__gte=1),
                name='ck_outbox_event_version_pos',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.event_type} v{self.event_version} [{self.publish_status}]'


class InboxEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='inbox_events',
    )
    event = models.ForeignKey(
        OutboxEvent,
        on_delete=models.PROTECT,
        related_name='inbox_consumptions',
    )
    consumer_key = models.CharField(max_length=80)
    processed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'inbox_event'
        ordering = ['-processed_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_inbox_event_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'event', 'consumer_key'],
                name='uq_inbox_tenant_event_consumer',
            ),
        ]

    def clean(self):
        super().clean()
        if self.event_id and self.event.tenant_id != self.tenant_id:
            raise ValidationError({'event': 'El evento debe pertenecer al mismo tenant.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.consumer_key} <- {self.event_id}'
