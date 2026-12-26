import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class ImmutableClinicalQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise PermissionDenied('Los registros clínicos definitivos o inmutables no admiten update masivo.')

    def delete(self):
        raise PermissionDenied('Los registros clínicos definitivos o inmutables no admiten borrado.')


class ImmutableClinicalManager(models.Manager.from_queryset(ImmutableClinicalQuerySet)):
    pass


class MedicalRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='medical_records',
    )
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='medical_records',
    )
    record_number = models.CharField(max_length=50)
    opened_at = models.DateTimeField(default=timezone.now)
    last_attention_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'medical_record'
        ordering = ['-opened_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_medical_record_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'patient'],
                name='uq_medical_record_tenant_patient',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'record_number'],
                name='uq_medical_record_tenant_number',
            ),
        ]

    def clean(self):
        super().clean()
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            raise ValidationError({'patient': 'El paciente no pertenece al tenant.'})

    def save(self, *args, **kwargs):
        self.record_number = (self.record_number or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.record_number} ({self.patient.full_name})'


class ClinicalTemplate(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        APPROVED = 'approved', 'Aprobada'
        RETIRED = 'retired', 'Retirada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='clinical_templates',
    )
    specialty_code = models.CharField(max_length=40)
    name = models.CharField(max_length=150)
    version = models.PositiveIntegerField(default=1)
    schema = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'clinical_template'
        ordering = ['name', '-version']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_clinical_template_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'name', 'version'],
                name='uq_clinical_template_tenant_name_ver',
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name='ck_clinical_template_version_positive',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.version is not None and self.version < 1:
            errors['version'] = 'La versión de plantilla debe ser positiva.'
        if not isinstance(self.schema, dict):
            errors['schema'] = 'El esquema de plantilla debe ser un objeto JSON.'

        if self.pk and ClinicalTemplate.objects.filter(pk=self.pk).exists():
            previous = ClinicalTemplate.objects.get(pk=self.pk)
            if previous.status == self.Status.APPROVED:
                immutable_changed = (
                    previous.specialty_code != self.specialty_code
                    or previous.name != self.name
                    or previous.version != self.version
                    or previous.schema != self.schema
                )
                if immutable_changed:
                    errors['status'] = 'Una plantilla aprobada es inmutable; cree una nueva versión.'
                elif self.status not in (self.Status.APPROVED, self.Status.RETIRED):
                    errors['status'] = 'Una plantilla aprobada solo puede pasar a retired.'
            elif previous.status == self.Status.RETIRED and self.status != self.Status.RETIRED:
                errors['status'] = 'Una plantilla retirada no puede reactivarse.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.specialty_code = (self.specialty_code or '').strip().upper()
        self.name = (self.name or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.name} v{self.version} ({self.status})'


class Encounter(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        IN_PROGRESS = 'in_progress', 'En atención'
        CLOSED = 'closed', 'Cerrada'
        CANCELLED = 'cancelled', 'Cancelada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='encounters',
    )
    record = models.ForeignKey(
        MedicalRecord,
        on_delete=models.PROTECT,
        related_name='encounters',
    )
    admission = models.ForeignKey(
        'scheduling.Admission',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='encounters',
    )
    practitioner = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='encounters',
    )
    service = models.ForeignKey(
        'practitioners.Service',
        on_delete=models.PROTECT,
        related_name='encounters',
    )
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='encounters',
    )
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
    version = models.PositiveIntegerField(default=1)
    closed_by = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='closed_encounters',
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    clinical_context = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'encounter'
        ordering = ['-started_at']
        indexes = [
            models.Index(
                fields=['tenant', 'patient', '-started_at'],
                name='ix_encounter_tenant_pat_start',
            ),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_encounter_tenant_id'),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name='ck_encounter_version_positive',
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True) | Q(ended_at__gte=F('started_at')),
                name='ck_encounter_ended_after_started',
            ),
            models.CheckConstraint(
                condition=~Q(status='closed') | (Q(closed_by__isnull=False) & Q(closed_at__isnull=False)),
                name='ck_encounter_closed_has_actor_and_time',
            ),
        ]

    @property
    def is_locked(self) -> bool:
        return self.status in (self.Status.CLOSED, self.Status.CANCELLED)

    def clean(self):
        super().clean()
        errors = {}
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente no pertenece al tenant.'
        if self.record_id:
            if self.record.tenant_id != self.tenant_id:
                errors['record'] = 'El expediente no pertenece al tenant.'
            elif self.patient_id and self.record.patient_id != self.patient_id:
                errors['record'] = 'El expediente corresponde a otro paciente (DB-06).'
        if self.practitioner_id and self.practitioner.tenant_id != self.tenant_id:
            errors['practitioner'] = 'El profesional no pertenece al tenant.'
        if self.service_id and self.service.tenant_id != self.tenant_id:
            errors['service'] = 'El servicio no pertenece al tenant.'
        if self.admission_id:
            if self.admission.tenant_id != self.tenant_id:
                errors['admission'] = 'La admisión no pertenece al tenant.'
            elif self.patient_id and self.admission.patient_id != self.patient_id:
                errors['admission'] = 'La admisión corresponde a otro paciente (DB-06).'
            elif self.service_id and self.admission.branch_id != self.service.branch_id:
                errors['service'] = 'El servicio debe pertenecer a la misma sede de la admisión (DB-06).'
        if self.closed_by_id and self.closed_by.tenant_id != self.tenant_id:
            errors['closed_by'] = 'El actor de cierre no pertenece al tenant.'
        if self.ended_at and self.started_at and self.ended_at < self.started_at:
            errors['ended_at'] = 'La fecha de fin asistencial no puede preceder al inicio.'
        if self.status == self.Status.CLOSED and (not self.closed_by_id or not self.closed_at):
            errors['status'] = 'El cierre requiere actor autorizado y fecha real de cierre (DB-07).'

        if self.pk and Encounter.objects.filter(pk=self.pk).exists():
            previous = Encounter.objects.get(pk=self.pk)
            if previous.status == self.Status.CLOSED:
                errors['status'] = (
                    'Una atención cerrada no puede modificarse; utilice adendas clínicas (DB-07).'
                )
            elif previous.status == self.Status.CANCELLED:
                errors['status'] = 'Una atención cancelada no puede modificarse.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'Atención {self.patient.full_name} ({self.status})'


class EncounterSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='encounter_snapshots',
    )
    encounter = models.ForeignKey(
        Encounter,
        on_delete=models.PROTECT,
        related_name='snapshots',
    )
    version = models.PositiveIntegerField()
    document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        related_name='encounter_snapshots',
    )
    finalized_by = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        related_name='finalized_encounter_snapshots',
    )
    finalized_at = models.DateTimeField(default=timezone.now)
    schema_version = models.CharField(max_length=40, default='novo.clinical.encounter_snapshot.v1')
    previous = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='next_snapshots',
    )

    objects = ImmutableClinicalManager()

    class Meta:
        db_table = 'encounter_snapshot'
        ordering = ['encounter_id', 'version']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_encounter_snapshot_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'encounter', 'version'],
                name='uq_encounter_snapshot_tenant_enc_ver',
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name='ck_encounter_snapshot_version_positive',
            ),
            models.CheckConstraint(
                condition=Q(previous__isnull=True) | ~Q(previous=F('id')),
                name='ck_encounter_snapshot_no_self_prev',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.encounter_id and self.encounter.tenant_id != self.tenant_id:
            errors['encounter'] = 'La atención no pertenece al tenant.'
        if self.document_id and self.document.tenant_id != self.tenant_id:
            errors['document'] = 'El documento del snapshot no pertenece al tenant.'
        if self.finalized_by_id and self.finalized_by.tenant_id != self.tenant_id:
            errors['finalized_by'] = 'El actor de cierre no pertenece al tenant.'
        if self.version is not None and self.version < 1:
            errors['version'] = 'La versión del snapshot debe ser positiva.'
        if self.previous_id:
            if self.previous_id == self.id:
                errors['previous'] = 'Un snapshot no puede referenciarse a sí mismo (DB-08).'
            elif self.previous.tenant_id != self.tenant_id:
                errors['previous'] = 'El snapshot previo no pertenece al tenant.'
            elif self.previous.encounter_id != self.encounter_id:
                errors['previous'] = 'El snapshot previo debe pertenecer a la misma atención (DB-08).'
            elif self.version != self.previous.version + 1:
                errors['version'] = 'La versión del snapshot debe ser estrictamente consecutiva (DB-08).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk and EncounterSnapshot.objects.filter(pk=self.pk).exists():
            raise PermissionDenied('EncounterSnapshot es inmutable y no puede modificarse (DB-07).')
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('EncounterSnapshot es inmutable y no puede eliminarse (DB-07).')

    def __str__(self) -> str:
        return f'Snapshot v{self.version} ({self.encounter_id})'


class ClinicalNote(models.Model):
    class NoteType(models.TextChoices):
        EVOLUTION = 'evolution', 'Evolución'
        ANAMNESIS = 'anamnesis', 'Anamnesis'
        ASSESSMENT = 'assessment', 'Valoración'
        DISCHARGE = 'discharge', 'Egreso'
        PROCEDURE = 'procedure', 'Procedimiento'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='clinical_notes',
    )
    encounter = models.ForeignKey(
        Encounter,
        on_delete=models.PROTECT,
        related_name='notes',
    )
    template = models.ForeignKey(
        ClinicalTemplate,
        on_delete=models.PROTECT,
        related_name='notes',
    )
    author = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='clinical_notes',
    )
    note_type = models.CharField(
        max_length=30,
        choices=NoteType.choices,
        default=NoteType.EVOLUTION,
    )
    content = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)
    finalized_at = models.DateTimeField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'clinical_note'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_clinical_note_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'encounter', 'note_type', 'version'],
                name='uq_clinical_note_enc_type_ver',
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name='ck_clinical_note_version_positive',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.encounter_id and self.encounter.tenant_id != self.tenant_id:
            errors['encounter'] = 'La atención no pertenece al tenant.'
        if self.template_id and self.template.tenant_id != self.tenant_id:
            errors['template'] = 'La plantilla no pertenece al tenant.'
        if self.author_id and self.author.tenant_id != self.tenant_id:
            errors['author'] = 'El autor no pertenece al tenant.'
        if not isinstance(self.content, dict):
            errors['content'] = 'El contenido de la nota debe ser un objeto JSON.'

        is_existing = bool(self.pk and ClinicalNote.objects.filter(pk=self.pk).exists())
        if is_existing:
            previous = ClinicalNote.objects.get(pk=self.pk)
            if previous.finalized_at is not None:
                raise PermissionDenied(
                    'Una nota clínica definitiva es inmutable; agregue una adenda (DB-07).'
                )
        elif self.encounter_id and self.encounter.is_locked:
            errors['encounter'] = (
                'No pueden crearse notas nuevas en una atención cerrada o cancelada (DB-07).'
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.finalized_at is not None or self.encounter.is_locked:
            raise PermissionDenied('No puede eliminarse una nota clínica definitiva (DB-07).')
        super().delete(*args, **kwargs)

    def __str__(self) -> str:
        return f'Nota {self.note_type} v{self.version} ({self.encounter_id})'


class ClinicalAmendment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='clinical_amendments',
    )
    note = models.ForeignKey(
        ClinicalNote,
        on_delete=models.PROTECT,
        related_name='amendments',
    )
    author = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='clinical_amendments',
    )
    reason = models.TextField()
    content = models.JSONField(default=dict, blank=True)
    recorded_at = models.DateTimeField(default=timezone.now)
    snapshot = models.ForeignKey(
        EncounterSnapshot,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='amendments',
    )

    objects = ImmutableClinicalManager()

    class Meta:
        db_table = 'clinical_amendment'
        ordering = ['recorded_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_clinical_amendment_tenant_id',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not (self.reason or '').strip():
            errors['reason'] = 'El motivo de la adenda es obligatorio.'
        if not isinstance(self.content, dict) or not self.content:
            errors['content'] = 'La adenda debe incluir contenido estructurado.'
        if self.note_id:
            if self.note.tenant_id != self.tenant_id:
                errors['note'] = 'La nota clínica no pertenece al tenant.'
            elif self.note.finalized_at is None:
                errors['note'] = 'Solo pueden agregarse adendas a notas definitivas cerradas (DB-07).'
        if self.author_id and self.author.tenant_id != self.tenant_id:
            errors['author'] = 'El autor de la adenda no pertenece al tenant.'
        if self.snapshot_id:
            if self.snapshot.tenant_id != self.tenant_id:
                errors['snapshot'] = 'El snapshot no pertenece al tenant.'
            elif self.note_id and self.snapshot.encounter_id != self.note.encounter_id:
                errors['snapshot'] = (
                    'La adenda no puede referenciar un snapshot de otra atención (DB-08).'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk and ClinicalAmendment.objects.filter(pk=self.pk).exists():
            raise PermissionDenied('Las adendas clínicas son inmutables y append-only (DB-08).')
        self.reason = (self.reason or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('Las adendas clínicas son inmutables y no pueden eliminarse (DB-08).')

    def __str__(self) -> str:
        return f'Adenda nota {self.note_id} ({self.recorded_at:%Y-%m-%d})'


class ClinicalHistory(models.Model):
    class Category(models.TextChoices):
        ALLERGY = 'allergy', 'Alergia'
        PERSONAL = 'personal', 'Personal'
        FAMILY = 'family', 'Familiar'
        SURGICAL = 'surgical', 'Quirúrgico'
        MEDICATION = 'medication', 'Farmacológico'

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activo'
        RESOLVED = 'resolved', 'Resuelto'
        INACTIVE = 'inactive', 'Inactivo'
        REFUTED = 'refuted', 'Descartado'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='clinical_histories',
    )
    record = models.ForeignKey(
        MedicalRecord,
        on_delete=models.PROTECT,
        related_name='history_entries',
    )
    encounter = models.ForeignKey(
        Encounter,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='history_entries',
    )
    category = models.CharField(max_length=30, choices=Category.choices)
    code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='clinical_history_entries',
    )
    description = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    recorded_by = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='recorded_histories',
    )
    previous = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='next_versions',
    )

    objects = ImmutableClinicalManager()

    class Meta:
        db_table = 'clinical_history'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_clinical_history_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(previous__isnull=True) | ~Q(previous=F('id')),
                name='ck_clinical_history_no_self_prev',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not (self.description or '').strip():
            errors['description'] = 'La descripción clínica es obligatoria.'
        if self.record_id and self.record.tenant_id != self.tenant_id:
            errors['record'] = 'El expediente no pertenece al tenant.'
        if self.encounter_id:
            if self.encounter.tenant_id != self.tenant_id:
                errors['encounter'] = 'La atención no pertenece al tenant.'
            elif self.record_id and self.encounter.record_id != self.record_id:
                errors['encounter'] = 'La atención no pertenece al mismo expediente (DB-06).'
            elif self.encounter.is_locked:
                errors['encounter'] = 'No puede asociarse un antecedente nuevo a una atención cerrada (DB-07).'
        if self.recorded_by_id and self.recorded_by.tenant_id != self.tenant_id:
            errors['recorded_by'] = 'El profesional registrador no pertenece al tenant.'
        if self.previous_id:
            if self.previous_id == self.id:
                errors['previous'] = 'Un antecedente no puede referenciarse a sí mismo.'
            elif self.previous.tenant_id != self.tenant_id:
                errors['previous'] = 'La versión anterior no pertenece al tenant.'
            elif self.record_id and self.previous.record_id != self.record_id:
                errors['previous'] = 'La versión anterior debe pertenecer al mismo expediente.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk and ClinicalHistory.objects.filter(pk=self.pk).exists():
            raise PermissionDenied(
                'Los antecedentes clínicos conservan historial inmutable; registre una nueva versión con previous.'
            )
        self.description = (self.description or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('Los antecedentes clínicos son inmutables y no pueden eliminarse.')

    def __str__(self) -> str:
        return f'{self.category}: {self.description[:40]}'


class Observation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='observations',
    )
    encounter = models.ForeignKey(
        Encounter,
        on_delete=models.PROTECT,
        related_name='observations',
    )
    code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='observations',
    )
    local_code = models.CharField(max_length=60)
    value_numeric = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    value_text = models.TextField(null=True, blank=True)
    unit_code = models.CharField(max_length=30, null=True, blank=True)
    observed_at = models.DateTimeField(default=timezone.now)
    author = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='observations',
    )

    class Meta:
        db_table = 'observation'
        ordering = ['observed_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_observation_tenant_id'),
            models.CheckConstraint(
                condition=Q(value_numeric__isnull=False) | Q(value_text__isnull=False),
                name='ck_observation_has_value',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not (self.local_code or '').strip():
            errors['local_code'] = 'El código normalizado interno es obligatorio.'
        if self.value_numeric is None and not (self.value_text or '').strip():
            errors['value_numeric'] = 'Debe ingresar un valor numérico o textual.'
        if self.encounter_id:
            if self.encounter.tenant_id != self.tenant_id:
                errors['encounter'] = 'La atención no pertenece al tenant.'
            elif self.encounter.is_locked:
                raise PermissionDenied(
                    'No pueden crearse ni editarse observaciones en una atención cerrada (DB-07).'
                )
        if self.author_id and self.author.tenant_id != self.tenant_id:
            errors['author'] = 'El autor no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.local_code = (self.local_code or '').strip().upper()
        if self.value_text is not None:
            self.value_text = self.value_text.strip() or None
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.encounter.is_locked:
            raise PermissionDenied('No pueden eliminarse observaciones de una atención cerrada (DB-07).')
        super().delete(*args, **kwargs)

    def __str__(self) -> str:
        val = self.value_numeric if self.value_numeric is not None else self.value_text
        return f'{self.local_code}: {val}'


class Diagnosis(models.Model):
    class Role(models.TextChoices):
        PRIMARY = 'primary', 'Principal'
        RELATED = 'related', 'Relacionado'

    class DiagnosisType(models.TextChoices):
        IMPRESSION = 'impression', 'Impresión diagnóstica'
        CONFIRMED_NEW = 'confirmed_new', 'Confirmado nuevo'
        CONFIRMED_REPEATED = 'confirmed_repeated', 'Confirmado repetido'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='diagnoses',
    )
    encounter = models.ForeignKey(
        Encounter,
        on_delete=models.PROTECT,
        related_name='diagnoses',
    )
    code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        related_name='diagnoses',
    )
    diagnosis_role = models.CharField(max_length=20, choices=Role.choices, default=Role.PRIMARY)
    diagnosis_type = models.CharField(
        max_length=30,
        choices=DiagnosisType.choices,
        null=True,
        blank=True,
    )
    author = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='diagnoses',
    )
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'diagnosis'
        ordering = ['diagnosis_role', 'recorded_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_diagnosis_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'encounter'],
                condition=Q(diagnosis_role='primary'),
                name='uq_diagnosis_one_primary_per_enc',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.encounter_id:
            if self.encounter.tenant_id != self.tenant_id:
                errors['encounter'] = 'La atención no pertenece al tenant.'
            elif self.encounter.is_locked:
                raise PermissionDenied(
                    'No pueden crearse ni modificarse diagnósticos en una atención cerrada (DB-07).'
                )
        if self.author_id and self.author.tenant_id != self.tenant_id:
            errors['author'] = 'El autor no pertenece al tenant.'
        if self.code_id:
            release = self.code.release
            if not release.catalog_key.upper().startswith('CIE'):
                errors['code'] = (
                    f'El código "{self.code.code}" pertenece al catálogo "{release.catalog_key}", '
                    'no a CIE diagnósticos (DB-29).'
                )
            elif release.status != release.Status.APPROVED:
                errors['code'] = (
                    f'El catálogo "{release.catalog_key} {release.version}" debe estar aprobado (DB-29).'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.encounter.is_locked:
            raise PermissionDenied('No pueden eliminarse diagnósticos de una atención cerrada (DB-07).')
        super().delete(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.code.code} ({self.diagnosis_role})'
