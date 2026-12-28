import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.utils import timezone


class AuditEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise PermissionDenied('Los eventos de auditoría son inmutables (append-only).')

    def delete(self):
        raise PermissionDenied('Los eventos de auditoría no pueden eliminarse.')


class AuditEventManager(models.Manager.from_queryset(AuditEventQuerySet)):
    pass


class AuditEvent(models.Model):
    class Outcome(models.TextChoices):
        ALLOWED = 'allowed', 'Permitido'
        DENIED = 'denied', 'Denegado'
        FAILED = 'failed', 'Fallido'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='audit_events',
    )
    actor = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='audit_events',
    )
    action = models.CharField(max_length=80)
    target_type = models.CharField(max_length=60)
    target_id = models.UUIDField(null=True, blank=True)
    purpose = models.CharField(max_length=120, null=True, blank=True)
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    correlation_id = models.UUIDField(default=uuid.uuid4)
    occurred_at = models.DateTimeField(default=timezone.now)
    metadata = models.JSONField(default=dict, blank=True)

    objects = AuditEventManager()

    class Meta:
        db_table = 'audit_event'
        ordering = ['-occurred_at', '-created_at']
        indexes = [
            models.Index(
                fields=['tenant', '-occurred_at'],
                name='idx_audit_tenant_occurred',
            ),
            models.Index(
                fields=['tenant', 'target_type', 'target_id', '-occurred_at'],
                name='idx_audit_tenant_target_time',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_audit_event_tenant_id',
            ),
        ]

    def clean(self):
        super().clean()
        if self.actor_id and self.actor.tenant_id != self.tenant_id:
            raise ValidationError({'actor': 'El actor debe pertenecer al mismo tenant.'})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionDenied('Los eventos de auditoría son inmutables (append-only).')
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('Los eventos de auditoría no pueden eliminarse.')

    def __str__(self) -> str:
        return f'{self.action} [{self.outcome}] ({self.tenant.tax_id})'
