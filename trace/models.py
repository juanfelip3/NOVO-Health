import uuid
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class SourceCoverage(models.Model):
    class DataKind(models.TextChoices):
        DELIVERY = 'delivery', 'Prestaciones'
        DISPENSING = 'dispensing', 'Dispensaciones'
        BILLING = 'billing', 'Facturación'
        AUTHORIZATION = 'authorization', 'Autorizaciones'

    class CoverageStatus(models.TextChoices):
        COMPLETE = 'complete', 'Completa y verificada'
        PARTIAL = 'partial', 'Parcial'
        UNKNOWN = 'unknown', 'Desconocida'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='source_coverages',
    )
    source = models.ForeignKey(
        'orders.SourceSystem',
        on_delete=models.PROTECT,
        related_name='coverages',
    )
    data_kind = models.CharField(max_length=30, choices=DataKind.choices)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    scope = models.JSONField(default=dict, blank=True)
    coverage_status = models.CharField(
        max_length=25, choices=CoverageStatus.choices, default=CoverageStatus.UNKNOWN
    )
    observed_at = models.DateTimeField(default=timezone.now)
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='source_coverages',
    )

    class Meta:
        db_table = 'source_coverage'
        ordering = ['-observed_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_src_cov_tenant_id'),
            models.CheckConstraint(
                condition=Q(period_end__gt=F('period_start')),
                name='ck_src_cov_period_valid',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.source_id and self.source.tenant_id != self.tenant_id:
            errors['source'] = 'La fuente no pertenece al tenant.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El soporte documental no pertenece al tenant.'
        if self.period_start and self.period_end and self.period_end <= self.period_start:
            errors['period_end'] = 'El fin del periodo debe ser posterior al inicio (DB-21).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.source.name} ({self.data_kind}: {self.coverage_status})'


class CareJourney(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Abierto'
        CLOSED = 'closed', 'Cerrado'
        SUSPENDED = 'suspended', 'Suspendido'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='care_journeys',
    )
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='care_journeys',
    )
    encounter = models.ForeignKey(
        'clinical.Encounter',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='care_journeys',
    )
    title = models.CharField(max_length=150)
    started_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'care_journey'
        ordering = ['-started_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_care_journey_tenant_id'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente no pertenece al tenant.'
        if self.encounter_id:
            if self.encounter.tenant_id != self.tenant_id:
                errors['encounter'] = 'La atención no pertenece al tenant.'
            elif self.patient_id and self.encounter.patient_id != self.patient_id:
                errors['encounter'] = 'La atención pertenece a otro paciente (DB-06).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.title = (self.title or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)


class CareRequirement(models.Model):
    class CoverageStatus(models.TextChoices):
        COMPLETE = 'complete', 'Completa'
        PARTIAL = 'partial', 'Parcial'
        UNKNOWN = 'unknown', 'Desconocida'
        NOT_APPLICABLE = 'not_applicable', 'No aplica'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        PARTIAL = 'partial', 'Cumplimiento parcial'
        COMPLETED = 'completed', 'Completado'
        CANCELLED = 'cancelled', 'Cancelado'
        UNKNOWN = 'unknown', 'No concluyente (sin cobertura)'
        NOT_APPLICABLE = 'not_applicable', 'No aplica'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='care_requirements',
    )
    journey = models.ForeignKey(
        CareJourney,
        on_delete=models.PROTECT,
        related_name='requirements',
    )
    order_item = models.ForeignKey(
        'orders.OrderItem',
        on_delete=models.PROTECT,
        related_name='care_requirements',
    )
    expected_quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_code = models.CharField(max_length=30)
    due_at = models.DateTimeField(null=True, blank=True)
    coverage_status = models.CharField(
        max_length=20, choices=CoverageStatus.choices, default=CoverageStatus.UNKNOWN
    )
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.UNKNOWN)
    opened_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)
    status_reason = models.CharField(max_length=80, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'care_requirement'
        ordering = ['-opened_at']
        indexes = [
            models.Index(fields=['tenant', 'status', 'due_at'], name='ix_care_req_tenant_st_due'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_care_req_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'journey', 'order_item'],
                name='uq_care_req_tenant_jrn_item',
            ),
            models.CheckConstraint(
                condition=Q(expected_quantity__gt=Decimal(0)),
                name='ck_care_req_qty_positive',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.journey_id and self.journey.tenant_id != self.tenant_id:
            errors['journey'] = 'El journey no pertenece al tenant.'
        if self.order_item_id:
            if self.order_item.tenant_id != self.tenant_id:
                errors['order_item'] = 'La línea de orden no pertenece al tenant.'
            elif self.journey_id and (
                self.order_item.order.encounter.patient_id != self.journey.patient_id
            ):
                errors['order_item'] = 'La orden pertenece a otro paciente distinto al journey (DB-20).'
        if self.expected_quantity is not None and self.expected_quantity <= 0:
            errors['expected_quantity'] = 'La cantidad esperada debe ser positiva.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)


class CareRequirementEvidence(models.Model):
    class Status(models.TextChoices):
        VERIFIED = 'verified', 'Verificada'
        DISPUTED = 'disputed', 'En revisión'
        REVOKED = 'revoked', 'Revocada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='care_requirement_evidences',
    )
    requirement = models.ForeignKey(
        CareRequirement,
        on_delete=models.PROTECT,
        related_name='evidences',
    )
    service_delivery = models.ForeignKey(
        'orders.ServiceDelivery',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='requirement_evidences',
    )
    dispensation = models.ForeignKey(
        'orders.Dispensation',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='requirement_evidences',
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_code = models.CharField(max_length=30)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.VERIFIED)
    verified_by = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='verified_requirement_evidences',
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'care_requirement_evidence'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_care_req_ev_tenant_id'),
            models.CheckConstraint(
                condition=(
                    Q(service_delivery__isnull=False, dispensation__isnull=True)
                    | Q(service_delivery__isnull=True, dispensation__isnull=False)
                ),
                name='ck_care_req_ev_xor_source',
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=Decimal(0)),
                name='ck_care_req_ev_qty_positive',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        has_srv = self.service_delivery_id is not None
        has_disp = self.dispensation_id is not None
        if has_srv == has_disp:
            errors['service_delivery'] = (
                'La evidencia debe referenciar exactamente una fuente: prestación O dispensación (DB-20).'
            )
        if self.requirement_id and self.requirement.tenant_id != self.tenant_id:
            errors['requirement'] = 'El requisito no pertenece al tenant.'
        if self.verified_by_id and self.verified_by.tenant_id != self.tenant_id:
            errors['verified_by'] = 'El verificador no pertenece al tenant.'
        unit = (self.unit_code or '').strip().upper()
        if has_srv and not errors:
            srv = self.service_delivery
            if srv.tenant_id != self.tenant_id:
                errors['service_delivery'] = 'La prestación no pertenece al tenant.'
            elif srv.status != srv.Status.CONFIRMED or srv.reverses_id is not None:
                errors['service_delivery'] = 'Solo pueden vincularse prestaciones confirmadas.'
            elif srv.patient_id != self.requirement.journey.patient_id:
                errors['service_delivery'] = 'La prestación pertenece a otro paciente (DB-20).'
            elif srv.unit_code != unit or self.requirement.unit_code != unit:
                errors['unit_code'] = 'La unidad debe coincidir con prestación y requisito (DB-20).'
        if has_disp and not errors:
            disp = self.dispensation
            if disp.tenant_id != self.tenant_id:
                errors['dispensation'] = 'La dispensación no pertenece al tenant.'
            elif disp.status != disp.Status.CONFIRMED or disp.reverses_id is not None:
                errors['dispensation'] = 'Solo pueden vincularse dispensaciones confirmadas.'
            elif disp.patient_id != self.requirement.journey.patient_id:
                errors['dispensation'] = 'La dispensación pertenece a otro paciente (DB-20).'
            elif disp.unit_code != unit or self.requirement.unit_code != unit:
                errors['unit_code'] = 'La unidad debe coincidir con dispensación y requisito (DB-20).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)


class TraceEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='trace_events',
    )
    journey = models.ForeignKey(
        CareJourney,
        on_delete=models.PROTECT,
        related_name='trace_events',
    )
    requirement = models.ForeignKey(
        CareRequirement,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='trace_events',
    )
    domain_event_id = models.UUIDField()
    source = models.ForeignKey(
        'orders.SourceSystem',
        on_delete=models.PROTECT,
        related_name='trace_events',
    )
    event_type = models.CharField(max_length=80)
    occurred_at = models.DateTimeField(default=timezone.now)
    reference_type = models.CharField(max_length=40)
    reference_id = models.UUIDField()
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='trace_events',
    )

    class Meta:
        db_table = 'trace_event'
        ordering = ['occurred_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_trace_event_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'journey', 'domain_event_id'],
                name='uq_trace_event_jrn_domain_ev',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.journey_id and self.journey.tenant_id != self.tenant_id:
            errors['journey'] = 'El journey no pertenece al tenant.'
        if self.requirement_id and self.requirement.tenant_id != self.tenant_id:
            errors['requirement'] = 'El requisito no pertenece al tenant.'
        if self.source_id and self.source.tenant_id != self.tenant_id:
            errors['source'] = 'La fuente no pertenece al tenant.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El soporte no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Reconciliation(models.Model):
    class Status(models.TextChoices):
        MATCH = 'match', 'Consistente'
        DISCREPANCY = 'discrepancy', 'Diferencia para revisión'
        INSUFFICIENT = 'insufficient', 'No concluyente (cobertura insuficiente)'
        NOT_APPLICABLE = 'not_applicable', 'No comparable / No aplica'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='reconciliations',
    )
    requirement = models.ForeignKey(
        CareRequirement,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reconciliations',
    )
    invoice_item = models.ForeignKey(
        'billing.InvoiceItem',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reconciliations',
    )
    rule = models.ForeignKey(
        'regulatory.ValidationRule',
        on_delete=models.PROTECT,
        related_name='reconciliations',
    )
    period_start = models.DateField()
    period_end = models.DateField()
    unit_code = models.CharField(max_length=30, null=True, blank=True)
    observed_quantity = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    billed_quantity = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    status = models.CharField(max_length=30, choices=Status.choices)
    evidence_refs = models.JSONField(default=dict, blank=True)
    evaluated_at = models.DateTimeField(default=timezone.now)
    supersedes = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='superseded_by',
    )
    coverage = models.ForeignKey(
        SourceCoverage,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reconciliations',
    )
    rule_engine_version = models.CharField(max_length=60, default='novo-integrity-0.1')
    expected_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    billed_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)

    class Meta:
        db_table = 'reconciliation'
        ordering = ['-evaluated_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_reconciliation_tenant_id'),
            models.CheckConstraint(
                condition=Q(period_end__gte=F('period_start')),
                name='ck_reconciliation_period_valid',
            ),
            models.CheckConstraint(
                condition=Q(supersedes__isnull=True) | ~Q(supersedes=F('id')),
                name='ck_reconciliation_no_self_sup',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.requirement_id and self.requirement.tenant_id != self.tenant_id:
            errors['requirement'] = 'El requisito no pertenece al tenant.'
        if self.invoice_item_id and self.invoice_item.tenant_id != self.tenant_id:
            errors['invoice_item'] = 'El concepto facturado no pertenece al tenant.'
        if self.coverage_id and self.coverage.tenant_id != self.tenant_id:
            errors['coverage'] = 'La declaración de cobertura no pertenece al tenant.'
        if self.supersedes_id and self.supersedes.tenant_id != self.tenant_id:
            errors['supersedes'] = 'La conciliación previa no pertenece al tenant.'
        if self.period_end and self.period_start and self.period_end < self.period_start:
            errors['period_end'] = 'El fin de ventana no puede preceder el inicio (DB-22).'
        if self.pk and Reconciliation.objects.filter(pk=self.pk).exists():
            raise PermissionDenied(
                'Los resultados históricos de conciliación son inmutables; cree una nueva evaluación con supersedes (DB-22).'
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.unit_code:
            self.unit_code = self.unit_code.strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)


class ReconciliationEvidence(models.Model):
    class EvidenceRole(models.TextChoices):
        CLINICAL = 'clinical', 'Clínica'
        FINANCIAL = 'financial', 'Financiera'
        SUPPORTING = 'supporting', 'Soporte'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='reconciliation_evidences',
    )
    reconciliation = models.ForeignKey(
        Reconciliation,
        on_delete=models.PROTECT,
        related_name='evidences',
    )
    allocation = models.ForeignKey(
        'billing.InvoiceItemAllocation',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reconciliation_evidences',
    )
    requirement_evidence = models.ForeignKey(
        CareRequirementEvidence,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reconciliation_evidences',
    )
    document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reconciliation_evidences',
    )
    evidence_role = models.CharField(max_length=25, choices=EvidenceRole.choices)

    class Meta:
        db_table = 'reconciliation_evidence'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_rec_ev_tenant_id'),
            models.CheckConstraint(
                condition=(
                    Q(allocation__isnull=False, requirement_evidence__isnull=True, document__isnull=True)
                    | Q(allocation__isnull=True, requirement_evidence__isnull=False, document__isnull=True)
                    | Q(allocation__isnull=True, requirement_evidence__isnull=True, document__isnull=False)
                ),
                name='ck_rec_ev_exact_one_source',
            ),
        ]

    def clean(self):
        super().clean()
        sources = sum(
            x is not None for x in (self.allocation_id, self.requirement_evidence_id, self.document_id)
        )
        if sources != 1:
            raise ValidationError(
                {'evidence_role': 'Debe indicar exactamente una fuente: allocation, requirement_evidence o document.'}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class CareAlert(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Abierta'
        ASSIGNED = 'assigned', 'Asignada'
        INVESTIGATING = 'investigating', 'En revisión'
        RESOLVED = 'resolved', 'Resuelta'
        DISMISSED = 'dismissed', 'Descartada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='care_alerts',
    )
    requirement = models.ForeignKey(
        CareRequirement,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='alerts',
    )
    reconciliation = models.ForeignKey(
        Reconciliation,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='alerts',
    )
    rule = models.ForeignKey(
        'regulatory.ValidationRule',
        on_delete=models.PROTECT,
        related_name='alerts',
    )
    fingerprint = models.CharField(max_length=64)
    severity = models.CharField(max_length=20, default='medium')
    reason = models.TextField()
    assigned_to = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='assigned_care_alerts',
    )
    due_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.OPEN)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'care_alert'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['tenant', 'status', 'due_at'], name='ix_care_alert_tenant_st_due'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_care_alert_tenant_id'),
            models.CheckConstraint(
                condition=Q(requirement__isnull=False) | Q(reconciliation__isnull=False),
                name='ck_care_alert_has_origin',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'fingerprint'],
                condition=Q(status__in=['open', 'assigned', 'investigating']),
                name='uq_care_alert_active_fp',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not self.requirement_id and not self.reconciliation_id:
            errors['requirement'] = 'Una alerta debe asociarse a un requisito o a una conciliación (DB-23).'
        if self.requirement_id and self.requirement.tenant_id != self.tenant_id:
            errors['requirement'] = 'El requisito no pertenece al tenant.'
        if self.reconciliation_id and self.reconciliation.tenant_id != self.tenant_id:
            errors['reconciliation'] = 'La conciliación no pertenece al tenant.'
        if (
            self.requirement_id
            and self.reconciliation_id
            and self.reconciliation.requirement_id
            and self.reconciliation.requirement_id != self.requirement_id
        ):
            errors['reconciliation'] = 'Requisito y conciliación deben corresponder al mismo caso (DB-23).'
        if self.assigned_to_id and self.assigned_to.tenant_id != self.tenant_id:
            errors['assigned_to'] = 'El responsable asignado no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class AlertAction(models.Model):
    class ActionType(models.TextChoices):
        ASSIGN = 'assign', 'Asignar'
        INVESTIGATE = 'investigate', 'Investigar'
        ESCALATE = 'escalate', 'Escalar'
        RESOLVE = 'resolve', 'Resolver'
        DISMISS = 'dismiss', 'Descartar'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='alert_actions',
    )
    alert = models.ForeignKey(
        CareAlert,
        on_delete=models.PROTECT,
        related_name='actions',
    )
    actor = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        related_name='alert_actions',
    )
    action_type = models.CharField(max_length=30, choices=ActionType.choices)
    reason = models.TextField()
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='alert_actions',
    )
    occurred_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'alert_action'
        ordering = ['occurred_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_alert_action_tenant_id'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not (self.reason or '').strip():
            errors['reason'] = 'Toda acción humana sobre una alerta requiere motivo documentado (DB-23).'
        if self.alert_id and self.alert.tenant_id != self.tenant_id:
            errors['alert'] = 'La alerta no pertenece al tenant.'
        if self.actor_id and self.actor.tenant_id != self.tenant_id:
            errors['actor'] = 'El actor no pertenece al tenant.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El soporte documental no pertenece al tenant.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk and AlertAction.objects.filter(pk=self.pk).exists():
            raise PermissionDenied('El historial de acciones sobre alertas es inmutable (DB-23).')
        self.reason = (self.reason or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)


class MetricSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='metric_snapshots',
    )
    metric_key = models.CharField(max_length=80)
    metric_version = models.PositiveIntegerField(default=1)
    period_start = models.DateField()
    period_end = models.DateField()
    dimensions = models.JSONField(default=dict, blank=True)
    numerator = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    denominator = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    unknown_count = models.PositiveIntegerField(default=0)
    computed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'metric_snapshot'
        ordering = ['-computed_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_metric_snap_tenant_id'),
            models.CheckConstraint(
                condition=Q(metric_version__gte=1),
                name='ck_metric_snap_ver_pos',
            ),
            models.CheckConstraint(
                condition=Q(period_end__gte=F('period_start')),
                name='ck_metric_snap_period_valid',
            ),
        ]

    def clean(self):
        super().clean()
        if self.period_end and self.period_start and self.period_end < self.period_start:
            raise ValidationError({'period_end': 'El fin del periodo no puede preceder el inicio.'})

    def save(self, *args, **kwargs):
        self.metric_key = (self.metric_key or '').strip().lower()
        self.full_clean()
        super().save(*args, **kwargs)
