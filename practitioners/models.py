import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q


class Practitioner(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activo'
        INACTIVE = 'inactive', 'Inactivo'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='practitioners',
    )
    membership = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='practitioners',
    )
    id_type = models.CharField(max_length=10)
    id_number = models.CharField(max_length=40)
    display_name = models.CharField(max_length=200)
    registration_ref = models.CharField(max_length=80, null=True, blank=True)
    specialty_code = models.CharField(max_length=30, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'practitioner'
        ordering = ['display_name']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_practitioner_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'id_type', 'id_number'],
                name='uq_practitioner_tenant_doc',
            ),
        ]

    def clean(self):
        super().clean()
        if self.id_type:
            self.id_type = self.id_type.strip().upper()
        if self.id_number:
            self.id_number = self.id_number.strip().upper()
        if self.specialty_code is not None:
            cleaned = self.specialty_code.strip().upper()
            self.specialty_code = cleaned or None
        if self.registration_ref is not None:
            cleaned = self.registration_ref.strip()
            self.registration_ref = cleaned or None

        if self.membership_id and self.membership.tenant_id != self.tenant_id:
            raise ValidationError(
                {'membership': 'La membresía vinculada debe pertenecer al mismo tenant.'}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE

    def __str__(self) -> str:
        return f'{self.display_name} ({self.id_type} {self.id_number})'


class Service(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='services',
    )
    branch = models.ForeignKey(
        'tenants.Branch',
        on_delete=models.PROTECT,
        related_name='services',
    )
    name = models.CharField(max_length=160)
    service_code = models.CharField(max_length=30)
    reps_service_ref = models.CharField(max_length=40, null=True, blank=True)
    modality_code = models.CharField(max_length=20)
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service'
        ordering = ['branch__name', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_service_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'branch', 'service_code'],
                name='uq_service_tenant_branch_code',
            ),
        ]

    def clean(self):
        super().clean()
        if self.service_code:
            self.service_code = self.service_code.strip().upper()
        if self.modality_code:
            self.modality_code = self.modality_code.strip().lower()
        if self.reps_service_ref is not None:
            cleaned = self.reps_service_ref.strip().upper()
            self.reps_service_ref = cleaned or None

        if self.branch_id and self.branch.tenant_id != self.tenant_id:
            raise ValidationError({'branch': 'La sede debe pertenecer al mismo tenant.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.name} ({self.service_code})'


class PractitionerService(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='practitioner_services',
    )
    practitioner = models.ForeignKey(
        Practitioner,
        on_delete=models.PROTECT,
        related_name='service_assignments',
    )
    service = models.ForeignKey(
        Service,
        on_delete=models.PROTECT,
        related_name='practitioner_assignments',
    )
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'practitioner_service'
        ordering = ['-valid_from']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_practitioner_service_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=F('valid_from')),
                name='ck_pract_service_valid_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if self.practitioner_id and self.practitioner.tenant_id != self.tenant_id:
            errors['practitioner'] = 'El profesional debe pertenecer al mismo tenant.'
        if self.service_id and self.service.tenant_id != self.tenant_id:
            errors['service'] = 'El servicio debe pertenecer al mismo tenant.'
        if self.valid_to is not None and self.valid_from is not None and self.valid_to < self.valid_from:
            errors['valid_to'] = 'La fecha fin no puede ser anterior al inicio.'

        if not errors and self.practitioner_id and self.service_id and self.valid_from is not None:
            overlapping = PractitionerService.objects.filter(
                tenant_id=self.tenant_id,
                practitioner_id=self.practitioner_id,
                service_id=self.service_id,
            ).exclude(pk=self.pk)
            if self.valid_to is not None:
                overlapping = overlapping.filter(valid_from__lte=self.valid_to)
            overlapping = overlapping.filter(
                Q(valid_to__isnull=True) | Q(valid_to__gte=self.valid_from)
            )
            if overlapping.exists():
                errors['valid_from'] = (
                    'Ya existe una asignación vigente o solapada para este profesional y servicio.'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.practitioner.display_name} -> {self.service.name}'
