import uuid
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class MedicalOrder(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        ISSUED = 'issued', 'Emitida'
        CANCELLED = 'cancelled', 'Cancelada'
        SUPERSEDED = 'superseded', 'Sustituida'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='medical_orders',
    )
    encounter = models.ForeignKey(
        'clinical.Encounter',
        on_delete=models.PROTECT,
        related_name='medical_orders',
    )
    author = models.ForeignKey(
        'practitioners.Practitioner',
        on_delete=models.PROTECT,
        related_name='medical_orders',
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    previous_order = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='superseding_orders',
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='cancelled_medical_orders',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'medical_order'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_medical_order_tenant_id'),
            models.CheckConstraint(
                condition=Q(previous_order__isnull=True) | ~Q(previous_order=F('id')),
                name='ck_medical_order_no_self_prev',
            ),
            models.CheckConstraint(
                condition=~Q(status='issued') | Q(issued_at__isnull=False),
                name='ck_medical_order_issued_has_ts',
            ),
            models.CheckConstraint(
                condition=~Q(status='cancelled')
                | (Q(cancelled_at__isnull=False) & Q(cancelled_by__isnull=False)),
                name='ck_medical_order_cancelled_has_actor',
            ),
        ]

    @property
    def is_editable(self) -> bool:
        return self.status == self.Status.DRAFT

    def clean(self):
        super().clean()
        errors = {}
        if self.encounter_id and self.encounter.tenant_id != self.tenant_id:
            errors['encounter'] = 'La atención no pertenece al tenant.'
        if self.author_id and self.author.tenant_id != self.tenant_id:
            errors['author'] = 'El prescriptor no pertenece al tenant.'
        if self.previous_order_id:
            if self.previous_order_id == self.id:
                errors['previous_order'] = 'Una orden no puede sustituirse a sí misma.'
            elif self.previous_order.tenant_id != self.tenant_id:
                errors['previous_order'] = 'La orden anterior no pertenece al tenant.'
            elif self.encounter_id and (
                self.previous_order.encounter.patient_id != self.encounter.patient_id
            ):
                errors['previous_order'] = 'La orden sustituida pertenece a otro paciente (DB-06).'
        if self.cancelled_by_id and self.cancelled_by.tenant_id != self.tenant_id:
            errors['cancelled_by'] = 'El actor de cancelación no pertenece al tenant.'
        if self.status == self.Status.CANCELLED and not (self.cancellation_reason or '').strip():
            errors['cancellation_reason'] = 'La cancelación de una orden requiere motivo (DB-09).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'Orden {str(self.id)[:8]} ({self.status})'


class OrderItem(models.Model):
    class Kind(models.TextChoices):
        SERVICE = 'service', 'Servicio / Procedimiento'
        MEDICATION = 'medication', 'Medicamento'
        REFERRAL = 'referral', 'Interconsulta / Remisión'

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activa'
        CANCELLED = 'cancelled', 'Cancelada'
        COMPLETED = 'completed', 'Completada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='order_items',
    )
    order = models.ForeignKey(
        MedicalOrder,
        on_delete=models.PROTECT,
        related_name='items',
    )
    code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        related_name='order_items',
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_code = models.CharField(max_length=30)
    dosage_instructions = models.TextField(null=True, blank=True)
    expected_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    instructions_schema_version = models.CharField(max_length=40, null=True, blank=True)
    instructions_data = models.JSONField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'order_item'
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['tenant', 'order'], name='ix_order_item_tenant_order'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_order_item_tenant_id'),
            models.CheckConstraint(
                condition=Q(quantity__gt=Decimal(0)),
                name='ck_order_item_quantity_positive',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.quantity is not None and self.quantity <= 0:
            errors['quantity'] = 'La cantidad ordenada debe ser mayor a cero (DB-10).'
        if not (self.unit_code or '').strip():
            errors['unit_code'] = 'La unidad de medida es obligatoria.'
        if self.order_id and self.order.tenant_id != self.tenant_id:
            errors['order'] = 'La orden médica no pertenece al tenant.'

        if self.code_id:
            release = self.code.release
            if release.status != release.Status.APPROVED:
                errors['code'] = (
                    f'El catálogo "{release.catalog_key} {release.version}" debe estar aprobado (DB-29).'
                )
            elif self.kind == self.Kind.MEDICATION and release.catalog_key.upper() != 'MEDICAMENTOS':
                errors['code'] = (
                    f'Una línea de medicamento requiere catálogo MEDICAMENTOS, no "{release.catalog_key}" (DB-29).'
                )
            elif self.kind in (self.Kind.SERVICE, self.Kind.REFERRAL) and (
                release.catalog_key.upper() != 'CUPS'
            ):
                errors['code'] = (
                    f'Una línea de servicio/remisión requiere catálogo CUPS, no "{release.catalog_key}" (DB-29).'
                )

        is_existing = bool(self.pk and OrderItem.objects.filter(pk=self.pk).exists())
        if is_existing:
            previous = OrderItem.objects.select_related('order').get(pk=self.pk)
            if previous.order.status != MedicalOrder.Status.DRAFT:
                content_changed = (
                    previous.code_id != self.code_id
                    or previous.kind != self.kind
                    or previous.quantity != self.quantity
                    or previous.unit_code != (self.unit_code or '').strip().upper()
                    or previous.dosage_instructions != self.dosage_instructions
                    or previous.instructions_data != self.instructions_data
                )
                if content_changed:
                    raise PermissionDenied(
                        'Una orden emitida no permite modificar cantidades ni instrucciones; '
                        'cree una orden sustituta (DB-09).'
                    )
        elif self.order_id and self.order.status != MedicalOrder.Status.DRAFT:
            errors['order'] = (
                'No pueden agregarse ítems a una orden que ya fue emitida o cancelada (DB-09).'
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.order.status != MedicalOrder.Status.DRAFT:
            raise PermissionDenied('No pueden eliminarse ítems de una orden emitida (DB-09).')
        super().delete(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.code.code} x {self.quantity} {self.unit_code}'


class Authorization(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        APPROVED = 'approved', 'Aprobada'
        DENIED = 'denied', 'Negada'
        EXPIRED = 'expired', 'Vencida'
        UNKNOWN = 'unknown', 'Desconocida'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='order_authorizations',
    )
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='authorizations',
    )
    payer = models.ForeignKey(
        'patients.Payer',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='order_authorizations',
    )
    reference = models.CharField(max_length=100, null=True, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    unit_code = models.CharField(max_length=30, null=True, blank=True)
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='order_authorizations',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'authorization'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_authorization_tenant_id'),
            models.CheckConstraint(
                condition=Q(quantity__isnull=True) | Q(quantity__gt=Decimal(0)),
                name='ck_authorization_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(valid_from__isnull=True)
                | Q(valid_to__isnull=True)
                | Q(valid_to__gte=F('valid_from')),
                name='ck_authorization_valid_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.order_item_id and self.order_item.tenant_id != self.tenant_id:
            errors['order_item'] = 'La línea de orden no pertenece al tenant.'
        if self.payer_id and self.payer.tenant_id != self.tenant_id:
            errors['payer'] = 'El pagador no pertenece al tenant.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El soporte documental no pertenece al tenant.'
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            errors['valid_to'] = 'La fecha de vencimiento no puede preceder el inicio.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.unit_code:
            self.unit_code = self.unit_code.strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'Autorización {self.reference or str(self.id)[:8]} ({self.status})'


class SourceSystem(models.Model):
    class SourceType(models.TextChoices):
        INTERNAL = 'internal', 'Interno (NOVO Health)'
        HIS = 'his', 'HIS Externo'
        PHARMACY = 'pharmacy', 'Gestor Farmacéutico'
        PAYER = 'payer', 'EPS / Pagador'
        GOVERNMENT = 'government', 'Entidad Gubernamental'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='source_systems',
    )
    name = models.CharField(max_length=160)
    source_type = models.CharField(max_length=30, choices=SourceType.choices)
    external_namespace = models.CharField(max_length=100)
    active = models.BooleanField(default=True)
    contract_ref = models.CharField(max_length=150, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'source_system'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_source_system_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'external_namespace'],
                name='uq_source_system_tenant_ns',
            ),
        ]

    def save(self, *args, **kwargs):
        self.name = (self.name or '').strip()
        self.external_namespace = (self.external_namespace or '').strip().lower()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.name} ({self.external_namespace})'


class ExternalIdentifier(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='external_identifiers',
    )
    source = models.ForeignKey(
        SourceSystem,
        on_delete=models.PROTECT,
        related_name='external_identifiers',
    )
    entity_type = models.CharField(max_length=40)
    internal_id = models.UUIDField()
    external_id = models.CharField(max_length=150)
    verified_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'external_identifier'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_external_identifier_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'source', 'entity_type', 'external_id'],
                name='uq_external_id_tenant_src_type_ext',
            ),
        ]

    def clean(self):
        super().clean()
        if self.source_id and self.source.tenant_id != self.tenant_id:
            raise ValidationError({'source': 'El sistema fuente no pertenece al tenant.'})

    def save(self, *args, **kwargs):
        self.entity_type = (self.entity_type or '').strip().lower()
        self.external_id = (self.external_id or '').strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.entity_type}:{self.external_id}'


class ServiceDelivery(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = 'confirmed', 'Confirmada'
        UNVERIFIED = 'unverified', 'No verificada'
        REVERSED = 'reversed', 'Reversada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='service_deliveries',
    )
    encounter = models.ForeignKey(
        'clinical.Encounter',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='service_deliveries',
    )
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='service_deliveries',
    )
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='service_deliveries',
    )
    code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        related_name='service_deliveries',
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_code = models.CharField(max_length=30)
    performed_at = models.DateTimeField(default=timezone.now)
    source = models.ForeignKey(
        SourceSystem,
        on_delete=models.PROTECT,
        related_name='service_deliveries',
    )
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='service_deliveries',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    recorded_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='recorded_service_deliveries',
    )
    reverses = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reversed_by',
    )
    external_event_key = models.CharField(max_length=160, null=True, blank=True)

    class Meta:
        db_table = 'service_delivery'
        ordering = ['-performed_at']
        indexes = [
            models.Index(fields=['tenant', 'order_item'], name='ix_srv_deliv_tenant_order_item'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_service_delivery_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'source', 'external_event_key'],
                condition=Q(external_event_key__isnull=False),
                name='uq_srv_deliv_tenant_src_ext_key',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'reverses'],
                condition=Q(reverses__isnull=False),
                name='uq_srv_deliv_single_reversal',
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=Decimal(0)),
                name='ck_srv_deliv_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(reverses__isnull=True) | ~Q(reverses=F('id')),
                name='ck_srv_deliv_no_self_reverse',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.quantity is not None and self.quantity <= 0:
            errors['quantity'] = 'La cantidad prestada debe ser mayor a cero (DB-10).'
        if not (self.unit_code or '').strip():
            errors['unit_code'] = 'La unidad de medida es obligatoria.'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente no pertenece al tenant.'
        if self.source_id and self.source.tenant_id != self.tenant_id:
            errors['source'] = 'La fuente no pertenece al tenant.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El soporte documental no pertenece al tenant.'
        if self.recorded_by_id and self.recorded_by.tenant_id != self.tenant_id:
            errors['recorded_by'] = 'El actor registrador no pertenece al tenant.'
        if self.encounter_id:
            if self.encounter.tenant_id != self.tenant_id:
                errors['encounter'] = 'La atención no pertenece al tenant.'
            elif self.patient_id and self.encounter.patient_id != self.patient_id:
                errors['encounter'] = 'La atención pertenece a otro paciente (DB-06).'
        if self.order_item_id:
            if self.order_item.tenant_id != self.tenant_id:
                errors['order_item'] = 'La línea de orden no pertenece al tenant.'
            elif self.patient_id and self.order_item.order.encounter.patient_id != self.patient_id:
                errors['order_item'] = 'La orden pertenece a otro paciente (DB-06 / DB-10).'
        if self.reverses_id:
            if self.reverses_id == self.id:
                errors['reverses'] = 'Un evento no puede reversarse a sí mismo (DB-11).'
            elif self.reverses.tenant_id != self.tenant_id:
                errors['reverses'] = 'El evento original no pertenece al tenant.'
            elif (
                self.reverses.patient_id != self.patient_id
                or self.reverses.order_item_id != self.order_item_id
                or self.reverses.code_id != self.code_id
                or self.reverses.unit_code != (self.unit_code or '').strip().upper()
                or self.reverses.quantity != self.quantity
            ):
                errors['reverses'] = (
                    'El reverso debe coincidir exactamente en paciente, orden, código, unidad y cantidad (DB-11).'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        if self.external_event_key is not None:
            self.external_event_key = self.external_event_key.strip() or None
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('Las prestaciones efectivas no se eliminan; utilice reverso explícito (DB-11).')

    def __str__(self) -> str:
        return f'Prestación {self.code.code} x {self.quantity} ({self.status})'


class Dispensation(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = 'confirmed', 'Confirmada'
        UNVERIFIED = 'unverified', 'No verificada'
        REVERSED = 'reversed', 'Reversada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='dispensations',
    )
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='dispensations',
    )
    source = models.ForeignKey(
        SourceSystem,
        on_delete=models.PROTECT,
        related_name='dispensations',
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_code = models.CharField(max_length=30)
    dispensed_at = models.DateTimeField(default=timezone.now)
    lot_ref = models.CharField(max_length=80, null=True, blank=True)
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='dispensations',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    recorded_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(
        'accounts.Membership',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='recorded_dispensations',
    )
    reverses = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reversed_by',
    )
    external_event_key = models.CharField(max_length=160, null=True, blank=True)
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        related_name='dispensations',
    )
    medication_code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        related_name='dispensations',
    )

    class Meta:
        db_table = 'dispensation'
        ordering = ['-dispensed_at']
        indexes = [
            models.Index(fields=['tenant', 'order_item'], name='ix_dispensation_tenant_orditem'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_dispensation_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'source', 'external_event_key'],
                condition=Q(external_event_key__isnull=False),
                name='uq_dispensation_tenant_src_ext_key',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'reverses'],
                condition=Q(reverses__isnull=False),
                name='uq_dispensation_single_reversal',
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=Decimal(0)),
                name='ck_dispensation_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(reverses__isnull=True) | ~Q(reverses=F('id')),
                name='ck_dispensation_no_self_reverse',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.quantity is not None and self.quantity <= 0:
            errors['quantity'] = 'La cantidad dispensada debe ser mayor a cero (DB-10).'
        if not (self.unit_code or '').strip():
            errors['unit_code'] = 'La unidad de medida es obligatoria.'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente no pertenece al tenant.'
        if self.source_id and self.source.tenant_id != self.tenant_id:
            errors['source'] = 'La fuente no pertenece al tenant.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El soporte documental no pertenece al tenant.'
        if self.recorded_by_id and self.recorded_by.tenant_id != self.tenant_id:
            errors['recorded_by'] = 'El actor registrador no pertenece al tenant.'
        if self.order_item_id:
            if self.order_item.tenant_id != self.tenant_id:
                errors['order_item'] = 'La línea de orden no pertenece al tenant.'
            elif self.order_item.kind != OrderItem.Kind.MEDICATION:
                errors['order_item'] = 'Una dispensación solo puede vincularse a una línea de medicamento.'
            elif self.patient_id and self.order_item.order.encounter.patient_id != self.patient_id:
                errors['order_item'] = 'La línea de orden pertenece a otro paciente (DB-06 / DB-10).'
        if self.medication_code_id:
            rel = self.medication_code.release
            if rel.catalog_key.upper() != 'MEDICAMENTOS' or rel.status != rel.Status.APPROVED:
                errors['medication_code'] = (
                    'El medicamento dispensado debe pertenecer a una versión aprobada de MEDICAMENTOS (DB-29).'
                )
        if self.reverses_id:
            if self.reverses_id == self.id:
                errors['reverses'] = 'Una dispensación no puede reversarse a sí misma (DB-11).'
            elif self.reverses.tenant_id != self.tenant_id:
                errors['reverses'] = 'La dispensación original no pertenece al tenant.'
            elif (
                self.reverses.patient_id != self.patient_id
                or self.reverses.order_item_id != self.order_item_id
                or self.reverses.medication_code_id != self.medication_code_id
                or self.reverses.unit_code != (self.unit_code or '').strip().upper()
                or self.reverses.quantity != self.quantity
            ):
                errors['reverses'] = (
                    'El reverso debe coincidir exactamente en paciente, orden, medicamento, unidad y cantidad (DB-11).'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        if self.external_event_key is not None:
            self.external_event_key = self.external_event_key.strip() or None
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied('Las dispensaciones no se eliminan; utilice reverso explícito (DB-11).')

    def __str__(self) -> str:
        return f'Dispensación {self.medication_code.code} x {self.quantity} ({self.status})'
