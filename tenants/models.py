import uuid

from django.db import models
from django.db.models import Q


class Tenant(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activa'
        SUSPENDED = 'suspended', 'Suspendida'
        CLOSED = 'closed', 'Cerrada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    legal_name = models.CharField(max_length=200)
    tax_id = models.CharField(max_length=30, unique=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    timezone = models.CharField(max_length=64, default='America/Bogota')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tenant'
        ordering = ['legal_name']

    def save(self, *args, **kwargs):
        if self.tax_id:
            self.tax_id = self.tax_id.strip().upper()
        super().save(*args, **kwargs)

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE

    def __str__(self) -> str:
        return f'{self.legal_name} ({self.tax_id})'


class Branch(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activa'
        INACTIVE = 'inactive', 'Inactiva'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.PROTECT,
        related_name='branches',
    )
    name = models.CharField(max_length=160)
    reps_code = models.CharField(max_length=30, null=True, blank=True)
    municipality_code = models.CharField(max_length=10)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'branch'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_branch_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'reps_code'],
                condition=Q(reps_code__isnull=False) & ~Q(reps_code=''),
                name='uq_branch_tenant_reps_code',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.reps_code is not None:
            cleaned = self.reps_code.strip().upper()
            self.reps_code = cleaned or None
        super().save(*args, **kwargs)

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE

    def __str__(self) -> str:
        return f'{self.name} ({self.tenant.tax_id})'
