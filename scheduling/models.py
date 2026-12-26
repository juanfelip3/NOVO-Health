import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class ScheduleBlock(models.Model):
    class Kind(models.TextChoices):
        AVAILABLE = 'available', 'Disponible'
        BLOCKED = 'blocked', 'Bloqueado'

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activo'
        CANCELLED = 'cancelled', 'Cancelado'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='schedule_blocks',
    )
    practitioner = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='schedule_blocks',
    )
    service = models.ForeignKey(
        'practitioners.Service',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='schedule_blocks',
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    kind = models.CharField(
        max_length=20,
        choices=Kind.choices,
        default=Kind.AVAILABLE,
    )
    reason = models.CharField(max_length=150, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'schedule_block'
        ordering = ['starts_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_schedule_block_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(ends_at__gt=F('starts_at')),
                name='ck_schedule_block_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors['ends_at'] = 'La hora de fin debe ser posterior a la hora de inicio.'
        if self.practitioner_id and self.practitioner.tenant_id != self.tenant_id:
            errors['practitioner'] = 'El profesional debe pertenecer al mismo tenant.'
        if self.service_id and self.service.tenant_id != self.tenant_id:
            errors['service'] = 'El servicio debe pertenecer al mismo tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.practitioner.display_name} [{self.kind}] {self.starts_at:%Y-%m-%d %H:%M}'


class Appointment(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = 'scheduled', 'Agendada'
        ATTENDED = 'attended', 'Atendida'
        CANCELLED = 'cancelled', 'Cancelada'
        NO_SHOW = 'no_show', 'Inasistencia'

    ACTIVE_STATUSES = (Status.SCHEDULED, Status.ATTENDED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='appointments',
    )
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='appointments',
    )
    practitioner = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='appointments',
    )
    service = models.ForeignKey(
        'practitioners.Service',
        on_delete=models.PROTECT,
        related_name='appointments',
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SCHEDULED,
    )
    reason = models.TextField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'appointment'
        ordering = ['starts_at']
        indexes = [
            models.Index(
                fields=['tenant', 'practitioner', 'starts_at'],
                name='idx_appt_tenant_pract_start',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_appointment_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(ends_at__gt=F('starts_at')),
                name='ck_appointment_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors['ends_at'] = 'La hora de fin debe ser posterior a la hora de inicio.'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente debe pertenecer al mismo tenant.'
        if self.practitioner_id and self.practitioner.tenant_id != self.tenant_id:
            errors['practitioner'] = 'El profesional debe pertenecer al mismo tenant.'
        if self.service_id and self.service.tenant_id != self.tenant_id:
            errors['service'] = 'El servicio debe pertenecer al mismo tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.patient.full_name} con {self.practitioner.display_name} ({self.starts_at:%Y-%m-%d %H:%M})'


class Admission(models.Model):
    class CoverageStatus(models.TextChoices):
        VERIFIED = 'verified', 'Verificada'
        UNKNOWN = 'unknown', 'Desconocida'
        NOT_APPLICABLE = 'not_applicable', 'No aplica'
        DENIED = 'denied', 'Denegada'

    class Status(models.TextChoices):
        OPEN = 'open', 'Abierta'
        CLOSED = 'closed', 'Cerrada'
        CANCELLED = 'cancelled', 'Cancelada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='admissions',
    )
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='admissions',
    )
    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='admissions',
    )
    branch = models.ForeignKey(
        'tenants.Branch',
        on_delete=models.PROTECT,
        related_name='admissions',
    )
    payer = models.ForeignKey(
        'patients.Payer',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='admissions',
    )
    admitted_at = models.DateTimeField(default=timezone.now)
    coverage_status = models.CharField(
        max_length=20,
        choices=CoverageStatus.choices,
        default=CoverageStatus.UNKNOWN,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'admission'
        ordering = ['-admitted_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_admission_tenant_id',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente debe pertenecer al mismo tenant.'
        if self.branch_id and self.branch.tenant_id != self.tenant_id:
            errors['branch'] = 'La sede debe pertenecer al mismo tenant.'
        if self.payer_id and self.payer.tenant_id != self.tenant_id:
            errors['payer'] = 'El pagador debe pertenecer al mismo tenant.'
        if self.appointment_id:
            if self.appointment.tenant_id != self.tenant_id:
                errors['appointment'] = 'La cita debe pertenecer al mismo tenant.'
            elif self.patient_id and self.appointment.patient_id != self.patient_id:
                errors['appointment'] = 'La cita indicada corresponde a otro paciente (DB-06).'
            elif self.branch_id and self.appointment.service.branch_id != self.branch_id:
                errors['branch'] = 'La sede de admisión debe coincidir con la sede del servicio de la cita.'
            elif self.appointment.status == Appointment.Status.CANCELLED:
                errors['appointment'] = 'No se puede admitir a partir de una cita cancelada.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'Admisión {self.patient.full_name} ({self.coverage_status})'
