import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class RegulatoryRelease(models.Model):
    class Standard(models.TextChoices):
        RIPS = 'RIPS', 'FEV-RIPS'
        FEV = 'FEV', 'Facturación Electrónica (FEV)'
        FHIR = 'FHIR', 'IHCE / HL7 FHIR (RDA)'
        TRACE = 'TRACE', 'NOVO Trace / Integrity'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        APPROVED = 'approved', 'Aprobada'
        RETIRED = 'retired', 'Retirada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    standard = models.CharField(max_length=30, choices=Standard.choices)
    version = models.CharField(max_length=80)
    norm_ref = models.CharField(max_length=150)
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    manifest = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        db_table = 'regulatory_release'
        ordering = ['standard', '-effective_from']
        constraints = [
            models.UniqueConstraint(
                fields=['standard', 'version'],
                name='uq_reg_release_std_ver',
            ),
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True) | Q(effective_to__gte=F('effective_from')),
                name='ck_reg_release_eff_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.effective_to and self.effective_from and self.effective_to < self.effective_from:
            errors['effective_to'] = 'La fecha fin de vigencia no puede preceder el inicio.'
        if self.pk and RegulatoryRelease.objects.filter(pk=self.pk).exists():
            previous = RegulatoryRelease.objects.get(pk=self.pk)
            if previous.status == self.Status.APPROVED:
                changed = (
                    previous.standard != self.standard
                    or previous.version != self.version
                    or previous.norm_ref != self.norm_ref
                    or previous.effective_from != self.effective_from
                    or previous.manifest != self.manifest
                )
                if changed:
                    raise PermissionDenied(
                        'Una versión normativa aprobada es inmutable; cree una nueva versión (DB-17).'
                    )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.version = (self.version or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.standard} {self.version} ({self.status})'


class ValidationRule(models.Model):
    class Origin(models.TextChoices):
        OFFICIAL = 'official', 'Oficial'
        INTERNAL = 'internal', 'Interna'

    class Severity(models.TextChoices):
        ERROR = 'error', 'Error'
        WARNING = 'warning', 'Advertencia'
        INFO = 'info', 'Informativa'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    release = models.ForeignKey(
        RegulatoryRelease,
        on_delete=models.PROTECT,
        related_name='rules',
    )
    rule_code = models.CharField(max_length=80)
    origin = models.CharField(max_length=20, choices=Origin.choices, default=Origin.INTERNAL)
    severity = models.CharField(max_length=20, choices=Severity.choices, default=Severity.ERROR)
    description = models.TextField()
    config = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'validation_rule'
        ordering = ['release_id', 'rule_code']
        constraints = [
            models.UniqueConstraint(
                fields=['release', 'rule_code'],
                name='uq_validation_rule_rel_code',
            ),
        ]

    def clean(self):
        super().clean()
        if self.release_id and self.release.status != RegulatoryRelease.Status.DRAFT:
            raise PermissionDenied(
                'No pueden agregarse ni modificarse reglas en un release normativo aprobado.'
            )

    def save(self, *args, **kwargs):
        self.rule_code = (self.rule_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.rule_code} ({self.severity})'


class IntegrationConfig(models.Model):
    class Environment(models.TextChoices):
        SANDBOX = 'sandbox', 'Pruebas / Sandbox'
        PRODUCTION = 'production', 'Producción'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='integration_configs',
    )
    source = models.ForeignKey(
        'orders.SourceSystem',
        on_delete=models.PROTECT,
        related_name='integration_configs',
    )
    environment = models.CharField(
        max_length=20, choices=Environment.choices, default=Environment.SANDBOX
    )
    adapter_key = models.CharField(max_length=60)
    endpoint_ref = models.TextField()
    secret_ref = models.TextField()
    enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'integration_config'
        ordering = ['adapter_key', 'environment']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_integ_cfg_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'source', 'environment', 'adapter_key'],
                name='uq_integ_cfg_tenant_src_env_adp',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.source_id and self.source.tenant_id != self.tenant_id:
            errors['source'] = 'El sistema fuente no pertenece al tenant.'
        endpoint = (self.endpoint_ref or '').strip()
        if not endpoint.startswith('https://'):
            errors['endpoint_ref'] = 'El endpoint externo debe usar esquema HTTPS explícito.'
        secret = (self.secret_ref or '').strip()
        if not secret.startswith(('vault://', 'env://', 'kms://', 'secret://')):
            errors['secret_ref'] = (  # nosec B105 — mensaje de error, no credencial
                'secret_ref debe ser una referencia lógica (vault://, env://, kms:// o secret://), '
                'nunca un secreto en texto plano.'
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.adapter_key = (self.adapter_key or '').strip().lower()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.adapter_key} [{self.environment}]'


class IntegrationOperation(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        RUNNING = 'running', 'En ejecución'
        SUCCEEDED = 'succeeded', 'Exitosa'
        FAILED = 'failed', 'Fallida'
        UNCERTAIN = 'uncertain', 'Estado incierto'
        DEAD = 'dead', 'Sin reintentos (Dead)'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='integration_operations',
    )
    config = models.ForeignKey(
        IntegrationConfig,
        on_delete=models.PROTECT,
        related_name='operations',
    )
    operation_type = models.CharField(max_length=80)
    idempotency_key = models.CharField(max_length=160)
    correlation_id = models.UUIDField(default=uuid.uuid4)
    request_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='integration_requests',
    )
    response_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='integration_responses',
    )
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.PENDING)
    attempt_count = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error_code = models.CharField(max_length=80, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'integration_operation'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'next_attempt_at'], name='ix_integ_op_status_next'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_integ_op_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'config', 'operation_type', 'idempotency_key'],
                name='uq_integ_op_idempotency',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.config_id and self.config.tenant_id != self.tenant_id:
            errors['config'] = 'La configuración de integración no pertenece al tenant.'
        if self.request_document_id and self.request_document.tenant_id != self.tenant_id:
            errors['request_document'] = 'El documento de solicitud no pertenece al tenant.'
        if self.response_document_id and self.response_document.tenant_id != self.tenant_id:
            errors['response_document'] = 'El documento de respuesta no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.operation_type = (self.operation_type or '').strip().lower()
        self.idempotency_key = (self.idempotency_key or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)


class IntegrationAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='integration_attempts',
    )
    operation = models.ForeignKey(
        IntegrationOperation,
        on_delete=models.PROTECT,
        related_name='attempts',
    )
    attempt_number = models.PositiveIntegerField()
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=25)
    response_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='integration_attempt_responses',
    )
    error_code = models.CharField(max_length=80, null=True, blank=True)

    class Meta:
        db_table = 'integration_attempt'
        ordering = ['operation_id', 'attempt_number']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_integ_att_tenant_id'),
            models.UniqueConstraint(
                fields=['operation', 'attempt_number'],
                name='uq_integ_att_op_num',
            ),
            models.CheckConstraint(
                condition=Q(attempt_number__gte=1),
                name='ck_integ_att_num_pos',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.operation_id and self.operation.tenant_id != self.tenant_id:
            errors['operation'] = 'La operación no pertenece al tenant.'
        if self.response_document_id and self.response_document.tenant_id != self.tenant_id:
            errors['response_document'] = 'El documento de respuesta no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class RipsDocument(models.Model):
    class Status(models.TextChoices):
        GENERATED = 'generated', 'Generado'
        IMPORTED = 'imported', 'Importado'
        PREVALIDATED = 'prevalidated', 'Prevalidado localmente'
        REJECTED = 'rejected', 'Rechazado'
        SUBMITTED = 'submitted', 'Enviado a MUV'
        VALIDATED = 'validated', 'Validado oficialmente'
        UNCERTAIN = 'uncertain', 'Incierto'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='rips_documents',
    )
    invoice = models.ForeignKey(
        'billing.Invoice',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='rips_documents',
    )
    adjustment = models.ForeignKey(
        'billing.BillingAdjustment',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='rips_documents',
    )
    release = models.ForeignKey(
        RegulatoryRelease,
        on_delete=models.PROTECT,
        related_name='rips_documents',
    )
    json_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        related_name='rips_json_documents',
    )
    fev_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='rips_fev_documents',
    )
    previous = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='next_versions',
    )
    transaction_kind = models.CharField(max_length=40, default='fev_rips_ambulatory')
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.GENERATED)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rips_document'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_rips_doc_tenant_id'),
            models.CheckConstraint(
                condition=Q(previous__isnull=True) | ~Q(previous=F('id')),
                name='ck_rips_doc_no_self_prev',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.release_id and self.release.standard != RegulatoryRelease.Standard.RIPS:
            errors['release'] = 'El release asociado al RIPS debe ser de estándar RIPS (DB-17).'
        if self.invoice_id and self.invoice.tenant_id != self.tenant_id:
            errors['invoice'] = 'La factura no pertenece al tenant.'
        if self.adjustment_id and self.adjustment.tenant_id != self.tenant_id:
            errors['adjustment'] = 'El ajuste no pertenece al tenant.'
        if self.json_document_id and self.json_document.tenant_id != self.tenant_id:
            errors['json_document'] = 'El archivo JSON RIPS no pertenece al tenant.'
        if self.fev_document_id and self.fev_document.tenant_id != self.tenant_id:
            errors['fev_document'] = 'El archivo XML FEV no pertenece al tenant.'
        if self.previous_id and self.previous.tenant_id != self.tenant_id:
            errors['previous'] = 'La versión anterior no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class RipsSubmission(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        REJECTED = 'rejected', 'Rechazado'
        VALIDATED = 'validated', 'Validado oficialmente'
        UNCERTAIN = 'uncertain', 'Incierto'
        TRANSPORT_ERROR = 'transport_error', 'Error de transporte'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='rips_submissions',
    )
    rips = models.ForeignKey(
        RipsDocument,
        on_delete=models.PROTECT,
        related_name='submissions',
    )
    operation = models.ForeignKey(
        IntegrationOperation,
        on_delete=models.PROTECT,
        related_name='rips_submissions',
    )
    response_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='rips_submission_responses',
    )
    cuv = models.CharField(max_length=150, null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.PENDING)
    submitted_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rips_submission'
        ordering = ['-submitted_at', '-created_at']
        indexes = [
            models.Index(fields=['tenant', 'rips', '-submitted_at'], name='ix_rips_sub_tenant_rips'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_rips_sub_tenant_id'),
            models.CheckConstraint(
                condition=Q(cuv__isnull=True)
                | (Q(status='validated') & Q(response_document__isnull=False)),
                name='ck_rips_sub_cuv_requires_official_resp',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.rips_id and self.rips.tenant_id != self.tenant_id:
            errors['rips'] = 'El documento RIPS no pertenece al tenant.'
        if self.operation_id and self.operation.tenant_id != self.tenant_id:
            errors['operation'] = 'La operación de integración no pertenece al tenant.'
        if self.response_document_id and self.response_document.tenant_id != self.tenant_id:
            errors['response_document'] = 'La respuesta no pertenece al tenant.'
        if self.cuv and (self.status != self.Status.VALIDATED or not self.response_document_id):
            errors['cuv'] = (
                'No puede registrarse CUV sin respuesta oficial validada y soporte documental (DB-17).'
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.cuv is not None:
            self.cuv = self.cuv.strip() or None
        self.full_clean()
        super().save(*args, **kwargs)


class RdaDocument(models.Model):
    class Kind(models.TextChoices):
        PATIENT = 'patient', 'Resumen de paciente'
        OUTPATIENT = 'outpatient', 'Atención ambulatoria'
        DISPENSING = 'dispensing', 'Dispensación'
        OTHER = 'other', 'Otro perfil RDA'

    class Status(models.TextChoices):
        GENERATED = 'generated', 'Generado'
        INVALID = 'invalid', 'Inválido'
        READY = 'ready', 'Listo para transmisión'
        SUBMITTED = 'submitted', 'Enviado a IHCE'
        ACCEPTED = 'accepted', 'Aceptado oficialmente'
        REJECTED = 'rejected', 'Rechazado'
        UNCERTAIN = 'uncertain', 'Incierto'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='rda_documents',
    )
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='rda_documents',
    )
    encounter = models.ForeignKey(
        'clinical.Encounter',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='rda_documents',
    )
    dispensation = models.ForeignKey(
        'orders.Dispensation',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='rda_documents',
    )
    release = models.ForeignKey(
        RegulatoryRelease,
        on_delete=models.PROTECT,
        related_name='rda_documents',
    )
    kind = models.CharField(max_length=30, choices=Kind.choices)
    payload_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        related_name='rda_payload_documents',
    )
    previous = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='next_versions',
    )
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.GENERATED)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rda_document'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_rda_doc_tenant_id'),
            models.CheckConstraint(
                condition=Q(previous__isnull=True) | ~Q(previous=F('id')),
                name='ck_rda_doc_no_self_prev',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.release_id and self.release.standard != RegulatoryRelease.Standard.FHIR:
            errors['release'] = 'El release de un RDA debe ser de estándar FHIR (DB-18).'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente no pertenece al tenant.'
        if self.payload_document_id and self.payload_document.tenant_id != self.tenant_id:
            errors['payload_document'] = 'El bundle FHIR no pertenece al tenant.'
        if self.encounter_id:
            if self.encounter.tenant_id != self.tenant_id:
                errors['encounter'] = 'La atención no pertenece al tenant.'
            elif self.patient_id and self.encounter.patient_id != self.patient_id:
                errors['encounter'] = 'La atención corresponde a otro paciente (DB-18).'
        if self.dispensation_id:
            if self.dispensation.tenant_id != self.tenant_id:
                errors['dispensation'] = 'La dispensación no pertenece al tenant.'
            elif self.patient_id and self.dispensation.patient_id != self.patient_id:
                errors['dispensation'] = 'La dispensación corresponde a otro paciente (DB-18).'
        if self.kind == self.Kind.OUTPATIENT and not self.encounter_id:
            errors['encounter'] = 'Un RDA de tipo outpatient requiere una atención asociada (DB-18).'
        if self.kind == self.Kind.DISPENSING and not self.dispensation_id:
            errors['dispensation'] = 'Un RDA de tipo dispensing requiere una dispensación asociada (DB-18).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class RdaSubmission(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        ACCEPTED = 'accepted', 'Aceptado'
        REJECTED = 'rejected', 'Rechazado'
        UNCERTAIN = 'uncertain', 'Incierto'
        TRANSPORT_ERROR = 'transport_error', 'Error de transporte'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='rda_submissions',
    )
    rda = models.ForeignKey(
        RdaDocument,
        on_delete=models.PROTECT,
        related_name='submissions',
    )
    operation = models.ForeignKey(
        IntegrationOperation,
        on_delete=models.PROTECT,
        related_name='rda_submissions',
    )
    response_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='rda_submission_responses',
    )
    remote_id = models.CharField(max_length=200, null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.PENDING)
    submitted_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rda_submission'
        ordering = ['-submitted_at', '-created_at']
        indexes = [
            models.Index(fields=['tenant', 'rda', '-submitted_at'], name='ix_rda_sub_tenant_rda'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_rda_sub_tenant_id'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.rda_id and self.rda.tenant_id != self.tenant_id:
            errors['rda'] = 'El RDA no pertenece al tenant.'
        if self.operation_id and self.operation.tenant_id != self.tenant_id:
            errors['operation'] = 'La operación no pertenece al tenant.'
        if self.response_document_id and self.response_document.tenant_id != self.tenant_id:
            errors['response_document'] = 'La respuesta no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class ValidationRun(models.Model):
    class Origin(models.TextChoices):
        LOCAL = 'local', 'Prevalidación local'
        OFFICIAL = 'official', 'Validación oficial'

    class Status(models.TextChoices):
        RUNNING = 'running', 'En ejecución'
        PASSED = 'passed', 'Aprobada sin errores'
        REJECTED = 'rejected', 'Con hallazgos bloqueantes'
        ERROR = 'error', 'Error técnico'
        UNKNOWN = 'unknown', 'Desconocido'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='validation_runs',
    )
    rips = models.ForeignKey(
        RipsDocument,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='validation_runs',
    )
    rda = models.ForeignKey(
        RdaDocument,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='validation_runs',
    )
    release = models.ForeignKey(
        RegulatoryRelease,
        on_delete=models.PROTECT,
        related_name='validation_runs',
    )
    operation = models.ForeignKey(
        IntegrationOperation,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='validation_runs',
    )
    origin = models.CharField(max_length=20, choices=Origin.choices, default=Origin.LOCAL)
    engine_version = models.CharField(max_length=80, default='novo-validator-0.1')
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.RUNNING)
    response_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='validation_run_responses',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'validation_run'
        ordering = ['-started_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_val_run_tenant_id'),
            models.CheckConstraint(
                condition=(
                    Q(rips__isnull=False, rda__isnull=True)
                    | Q(rips__isnull=True, rda__isnull=False)
                ),
                name='ck_val_run_xor_artifact',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        has_rips = self.rips_id is not None
        has_rda = self.rda_id is not None
        if has_rips == has_rda:
            errors['rips'] = 'Cada validation_run debe referenciar exactamente un artefacto: RIPS o RDA (DB-19).'
        if has_rips and self.rips.tenant_id != self.tenant_id:
            errors['rips'] = 'El RIPS no pertenece al tenant.'
        if has_rda and self.rda.tenant_id != self.tenant_id:
            errors['rda'] = 'El RDA no pertenece al tenant.'
        if self.operation_id and self.operation.tenant_id != self.tenant_id:
            errors['operation'] = 'La operación no pertenece al tenant.'
        if self.response_document_id and self.response_document.tenant_id != self.tenant_id:
            errors['response_document'] = 'La respuesta no pertenece al tenant.'
        if (
            self.origin == self.Origin.OFFICIAL
            and self.status in (self.Status.PASSED, self.Status.REJECTED)
            and not self.response_document_id
        ):
            errors['response_document'] = (
                'Una validación oficial concluida requiere evidencia documental de respuesta (DB-19).'
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class ValidationResult(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='validation_results',
    )
    run = models.ForeignKey(
        ValidationRun,
        on_delete=models.PROTECT,
        related_name='results',
    )
    rule = models.ForeignKey(
        ValidationRule,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='results',
    )
    rule_code = models.CharField(max_length=80)
    severity = models.CharField(max_length=25)
    path = models.TextField(null=True, blank=True)
    message = models.TextField()
    evaluated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'validation_result'
        ordering = ['evaluated_at', 'rule_code']
        indexes = [
            models.Index(fields=['tenant', 'run', 'severity'], name='ix_val_res_tenant_run_sev'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_val_res_tenant_id'),
        ]

    def clean(self):
        super().clean()
        if self.run_id and self.run.tenant_id != self.tenant_id:
            raise ValidationError({'run': 'La ejecución de validación no pertenece al tenant.'})

    def save(self, *args, **kwargs):
        self.rule_code = (self.rule_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)
