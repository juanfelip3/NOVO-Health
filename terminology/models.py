import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import F, Q


class CatalogRelease(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        APPROVED = 'approved', 'Aprobado'
        RETIRED = 'retired', 'Retirado'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    catalog_key = models.CharField(max_length=60)
    version = models.CharField(max_length=60)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    source_url = models.TextField()
    sha256 = models.CharField(max_length=64)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    class Meta:
        db_table = 'catalog_release'
        ordering = ['catalog_key', '-valid_from', 'version']
        constraints = [
            models.UniqueConstraint(
                fields=['catalog_key', 'version'],
                name='uq_catalog_release_key_version',
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=F('valid_from')),
                name='ck_catalog_release_valid_range',
            ),
        ]

    def clean(self):
        super().clean()
        if self.catalog_key:
            self.catalog_key = self.catalog_key.strip().upper()
        if self.version:
            self.version = self.version.strip()
        if self.sha256:
            self.sha256 = self.sha256.strip().lower()

        errors = {}
        if self.valid_to is not None and self.valid_from is not None and self.valid_to < self.valid_from:
            errors['valid_to'] = 'La fecha fin de vigencia no puede ser anterior al inicio.'

        if self.sha256 and len(self.sha256) != 64:
            errors['sha256'] = 'La huella SHA-256 debe tener exactamente 64 caracteres hexadecimales.'

        if self.status == self.Status.APPROVED and self.valid_from is not None:
            overlapping = CatalogRelease.objects.filter(
                catalog_key=self.catalog_key,
                status=self.Status.APPROVED,
            ).exclude(pk=self.pk)
            # Dos rangos [a1, a2] y [b1, b2] (NULL = infinito) se solapan si a1 <= b2 y b1 <= a2
            if self.valid_to is not None:
                overlapping = overlapping.filter(valid_from__lte=self.valid_to)
            overlapping = overlapping.filter(
                Q(valid_to__isnull=True) | Q(valid_to__gte=self.valid_from)
            )
            if overlapping.exists():
                errors['valid_from'] = (
                    'Ya existe una versión aprobada de este catálogo con vigencia solapada.'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            original = CatalogRelease.objects.get(pk=self.pk)
            if original.status != self.Status.DRAFT:
                immutable_fields = (
                    'catalog_key',
                    'version',
                    'valid_from',
                    'source_url',
                    'sha256',
                )
                for field in immutable_fields:
                    if getattr(self, field) != getattr(original, field):
                        raise PermissionDenied(
                            f'Un catálogo en estado {original.status} es inmutable (campo {field}).'
                        )
                if original.status == self.Status.RETIRED and self.status != self.Status.RETIRED:
                    raise PermissionDenied('Un catálogo retirado no puede reactivarse.')
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('Las versiones de catálogo no pueden eliminarse; deben retirarse.')

    def __str__(self) -> str:
        return f'{self.catalog_key} {self.version} [{self.status}]'


class CatalogItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    release = models.ForeignKey(
        CatalogRelease,
        on_delete=models.PROTECT,
        related_name='items',
    )
    code = models.CharField(max_length=60)
    label = models.TextField()
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'catalog_item'
        ordering = ['code']
        indexes = [
            models.Index(fields=['code'], name='idx_catalog_item_code'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['release', 'code'],
                name='uq_catalog_item_release_code',
            ),
        ]

    def clean(self):
        super().clean()
        if self.code:
            self.code = self.code.strip().upper()
        if self.release_id and self.release.status != CatalogRelease.Status.DRAFT:
            raise PermissionDenied(
                'No se pueden agregar ni modificar códigos en un catálogo ya publicado o retirado.'
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.release.status != CatalogRelease.Status.DRAFT:
            raise PermissionDenied(
                'No se pueden eliminar códigos de un catálogo ya publicado o retirado.'
            )
        super().delete(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.code} — {self.label[:60]}'
