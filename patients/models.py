import re
import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

ID_CLEAN_RE = re.compile(r'[\s.\-]+')


def normalize_identifier_value(raw: str) -> str:
    return ID_CLEAN_RE.sub('', (raw or '').strip()).upper()


class Payer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='payers',
    )
    name = models.CharField(max_length=200)
    payer_code = models.CharField(max_length=40)
    tax_id = models.CharField(max_length=30, null=True, blank=True)
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'payer'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_payer_tenant_id'),
            models.UniqueConstraint(fields=['tenant', 'payer_code'], name='uq_payer_tenant_code'),
        ]

    def save(self, *args, **kwargs):
        if self.payer_code:
            self.payer_code = self.payer_code.strip().upper()
        if self.tax_id is not None:
            cleaned = self.tax_id.strip().upper()
            self.tax_id = cleaned or None
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.name} ({self.payer_code})'


class Patient(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activo'
        INACTIVE = 'inactive', 'Inactivo'
        REVIEW = 'review', 'En revisión de identidad'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='patients',
    )
    given_names = models.CharField(max_length=160)
    family_names = models.CharField(max_length=160)
    birth_date = models.DateField(null=True, blank=True)
    sex_code = models.CharField(max_length=20, null=True, blank=True)
    municipality_code = models.CharField(max_length=10, null=True, blank=True)
    address = models.TextField(null=True, blank=True)
    phone = models.CharField(max_length=40, null=True, blank=True)
    email = models.EmailField(max_length=254, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'patient'
        ordering = ['family_names', 'given_names']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_patient_tenant_id'),
        ]

    @property
    def full_name(self) -> str:
        return f'{self.given_names} {self.family_names}'.strip()

    def save(self, *args, **kwargs):
        if self.given_names:
            self.given_names = self.given_names.strip()
        if self.family_names:
            self.family_names = self.family_names.strip()
        if self.email is not None:
            cleaned = self.email.strip().lower()
            self.email = cleaned or None
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.full_name} [{self.status}]'


class PatientIdentifier(models.Model):
    class VerificationStatus(models.TextChoices):
        VERIFIED = 'verified', 'Verificado'
        UNVERIFIED = 'unverified', 'Sin verificar'
        DISPUTED = 'disputed', 'En disputa'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='patient_identifiers',
    )
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name='identifiers',
    )
    id_type = models.CharField(max_length=15)
    id_value = models.CharField(max_length=60)
    issuer = models.CharField(max_length=80, default='CO')
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    verification_status = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.UNVERIFIED,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'patient_identifier'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_patient_identifier_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True)
                | Q(valid_from__isnull=True)
                | Q(valid_to__gte=F('valid_from')),
                name='ck_patient_id_valid_range',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'id_type', 'issuer', 'id_value'],
                condition=Q(valid_to__isnull=True),
                name='uq_patient_id_active_per_tenant',
            ),
        ]

    def clean(self):
        super().clean()
        if self.id_type:
            self.id_type = self.id_type.strip().upper()
        if self.id_value:
            self.id_value = normalize_identifier_value(self.id_value)
        if self.issuer:
            self.issuer = self.issuer.strip().upper()

        errors = {}
        if not self.id_value:
            errors['id_value'] = 'El valor del identificador no puede quedar vacío tras normalizar.'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente debe pertenecer al mismo tenant.'
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            errors['valid_to'] = 'La fecha fin de vigencia no puede ser anterior al inicio.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.id_type} {self.id_value} ({self.issuer})'


class PatientIdentityCase(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Abierto'
        REVIEWING = 'reviewing', 'En revisión'
        DISTINCT = 'distinct', 'Pacientes distintos'
        LINKED = 'linked', 'Equivalencia validada'
        REJECTED = 'rejected', 'Rechazado'

    ACTIVE_STATUSES = (Status.OPEN, Status.REVIEWING)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='patient_identity_cases',
    )
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name='identity_cases_primary',
    )
    candidate = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name='identity_cases_candidate',
    )
    status = models.CharField(
        max_length=25,
        choices=Status.choices,
        default=Status.OPEN,
    )
    reviewed_by = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reviewed_identity_cases',
    )
    decision_reason = models.TextField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'patient_identity_case'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_patient_id_case_tenant_id',
            ),
            models.CheckConstraint(
                condition=~Q(patient=F('candidate')),
                name='ck_patient_id_case_distinct_patients',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.patient_id and self.candidate_id and self.patient_id == self.candidate_id:
            errors['candidate'] = 'El paciente candidato debe ser distinto del paciente principal.'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente debe pertenecer al mismo tenant.'
        if self.candidate_id and self.candidate.tenant_id != self.tenant_id:
            errors['candidate'] = 'El candidato debe pertenecer al mismo tenant.'
        if self.reviewed_by_id and self.reviewed_by.tenant_id != self.tenant_id:
            errors['reviewed_by'] = 'El revisor debe pertenecer al mismo tenant.'

        if not errors and self.status in self.ACTIVE_STATUSES and self.patient_id and self.candidate_id:
            dup = (
                PatientIdentityCase.objects.filter(
                    tenant_id=self.tenant_id,
                    status__in=self.ACTIVE_STATUSES,
                )
                .filter(
                    Q(patient_id=self.patient_id, candidate_id=self.candidate_id)
                    | Q(patient_id=self.candidate_id, candidate_id=self.patient_id)
                )
                .exclude(pk=self.pk)
            )
            if dup.exists():
                errors['candidate'] = (
                    'Ya existe un caso activo de revisión de identidad para este par de pacientes.'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'Caso {self.id} [{self.status}]'


class Affiliation(models.Model):
    class VerificationStatus(models.TextChoices):
        DECLARED = 'declared', 'Declarada'
        VERIFIED = 'verified', 'Verificada'
        EXPIRED = 'expired', 'Vencida'
        DISPUTED = 'disputed', 'En disputa'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='affiliations',
    )
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name='affiliations',
    )
    payer = models.ForeignKey(
        Payer,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='affiliations',
    )
    regime_code = models.CharField(max_length=20, null=True, blank=True)
    user_type_code = models.CharField(max_length=20, null=True, blank=True)
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=80, default='declaracion_paciente')
    verification_status = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.DECLARED,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'affiliation'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_affiliation_tenant_id'),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True)
                | Q(valid_from__isnull=True)
                | Q(valid_to__gte=F('valid_from')),
                name='ck_affiliation_valid_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente debe pertenecer al mismo tenant.'
        if self.payer_id and self.payer.tenant_id != self.tenant_id:
            errors['payer'] = 'El pagador debe pertenecer al mismo tenant.'
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            errors['valid_to'] = 'La fecha fin no puede ser anterior al inicio.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        payer_label = self.payer.name if self.payer_id else 'Sin pagador'
        return f'{self.patient.full_name} — {payer_label}'


class PatientAuthorization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='patient_authorizations',
    )
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name='authorizations',
    )
    representative_ref = models.CharField(max_length=100, null=True, blank=True)
    purpose = models.CharField(max_length=100)
    legal_basis = models.CharField(max_length=100)
    document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='patient_authorizations',
    )
    valid_from = models.DateTimeField(default=timezone.now)
    valid_to = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'patient_authorization'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_patient_auth_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gt=F('valid_from')),
                name='ck_patient_auth_valid_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente debe pertenecer al mismo tenant.'
        if self.document_id and self.document.tenant_id != self.tenant_id:
            errors['document'] = 'El documento soporte debe pertenecer al mismo tenant.'
        if self.valid_to is not None and self.valid_from is not None and self.valid_to <= self.valid_from:
            errors['valid_to'] = 'La fecha fin debe ser posterior al inicio.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def is_effective(self, at=None) -> bool:
        now = at or timezone.now()
        if self.revoked_at is not None:
            return False
        if self.valid_from > now:
            return False
        return not (self.valid_to is not None and self.valid_to <= now)

    def revoke(self, at=None):
        if self.revoked_at is None:
            self.revoked_at = at or timezone.now()
            self.save(update_fields=['revoked_at', 'updated_at'])

    def __str__(self) -> str:
        return f'{self.patient.full_name} ({self.purpose})'
