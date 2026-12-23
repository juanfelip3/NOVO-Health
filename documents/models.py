import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import Q


class DocumentQuerySet(models.QuerySet):
    def delete(self):
        raise PermissionDenied('Los documentos privados no admiten borrado ordinario.')


class DocumentManager(models.Manager.from_queryset(DocumentQuerySet)):
    pass


class Document(models.Model):
    class Classification(models.TextChoices):
        CLINICAL = 'clinical', 'Clínico'
        FINANCIAL = 'financial', 'Financiero'
        REGULATORY = 'regulatory', 'Regulatorio'
        OTHER = 'other', 'Otro'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='documents',
    )
    storage_key = models.TextField()
    original_filename = models.CharField(max_length=255, blank=True, default='')
    media_type = models.CharField(max_length=100)
    size_bytes = models.BigIntegerField()
    sha256 = models.CharField(max_length=64)
    classification = models.CharField(
        max_length=30,
        choices=Classification.choices,
        default=Classification.OTHER,
    )
    previous_version = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='next_versions',
    )
    retention_until = models.DateField(null=True, blank=True)
    legal_hold = models.BooleanField(default=False)

    objects = DocumentManager()

    class Meta:
        db_table = 'document'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_document_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'storage_key'],
                name='uq_document_tenant_storage_key',
            ),
            models.CheckConstraint(
                condition=Q(size_bytes__gte=0),
                name='ck_document_size_non_negative',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.size_bytes is not None and self.size_bytes < 0:
            errors['size_bytes'] = 'El tamaño del documento no puede ser negativo.'
        if self.previous_version_id:
            if self.previous_version_id == self.id:
                errors['previous_version'] = 'Un documento no puede referenciarse a sí mismo.'
            elif self.previous_version.tenant_id != self.tenant_id:
                errors['previous_version'] = 'La versión anterior debe pertenecer al mismo tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            original = Document.objects.get(pk=self.pk)
            immutable_fields = (
                'tenant_id',
                'storage_key',
                'media_type',
                'size_bytes',
                'sha256',
                'previous_version_id',
            )
            for field in immutable_fields:
                if getattr(self, field) != getattr(original, field):
                    raise PermissionDenied(
                        f'El campo inmutable "{field}" de un documento no puede modificarse.'
                    )
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('Los documentos privados no admiten borrado ordinario.')

    def __str__(self) -> str:
        return f'{self.original_filename or self.id} ({self.media_type})'
