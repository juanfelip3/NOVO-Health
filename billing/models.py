import uuid
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Contract(models.Model):
    class Modality(models.TextChoices):
        EVENT = 'event', 'Por evento'
        PRIVATE = 'private', 'Particular'
        OTHER = 'other', 'Otra modalidad'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        ACTIVE = 'active', 'Vigente'
        EXPIRED = 'expired', 'Vencido'
        TERMINATED = 'terminated', 'Terminado'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='contracts',
    )
    payer = models.ForeignKey(
        'patients.Payer',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='contracts',
    )
    reference = models.CharField(max_length=100)
    modality = models.CharField(max_length=30, choices=Modality.choices, default=Modality.EVENT)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    cucon = models.CharField(max_length=100, null=True, blank=True)
    document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='contracts',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'contract'
        ordering = ['-valid_from', 'reference']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_contract_tenant_id'),
            models.UniqueConstraint(fields=['tenant', 'reference'], name='uq_contract_tenant_ref'),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=F('valid_from')),
                name='ck_contract_valid_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.payer_id and self.payer.tenant_id != self.tenant_id:
            errors['payer'] = 'El pagador no pertenece al tenant.'
        if self.document_id and self.document.tenant_id != self.tenant_id:
            errors['document'] = 'El soporte documental no pertenece al tenant.'
        if self.valid_to and self.valid_from and self.valid_to < self.valid_from:
            errors['valid_to'] = 'La fecha fin no puede preceder el inicio del contrato (DB-12).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.reference = (self.reference or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.reference} ({self.modality})'


class Tariff(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='tariffs',
    )
    contract = models.ForeignKey(
        Contract,
        on_delete=models.PROTECT,
        related_name='tariffs',
    )
    code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        related_name='tariffs',
    )
    unit_code = models.CharField(max_length=30)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tariff'
        ordering = ['contract_id', 'code__code', '-valid_from']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_tariff_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'contract', 'code', 'unit_code', 'version'],
                name='uq_tariff_tenant_key_version',
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gte=Decimal(0)),
                name='ck_tariff_unit_price_non_neg',
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name='ck_tariff_version_positive',
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=F('valid_from')),
                name='ck_tariff_valid_range',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.contract_id and self.contract.tenant_id != self.tenant_id:
            errors['contract'] = 'El contrato no pertenece al tenant.'
        if self.unit_price is not None and self.unit_price < 0:
            errors['unit_price'] = 'La tarifa unitaria no puede ser negativa (DB-12).'
        if self.valid_to and self.valid_from and self.valid_to < self.valid_from:
            errors['valid_to'] = 'La fecha fin de tarifa no puede preceder el inicio (DB-12).'

        # DB-12: evitar tarifas superpuestas para la misma clave (contract, code, unit_code)
        unit = (self.unit_code or '').strip().upper()
        if self.tenant_id and self.contract_id and self.code_id and unit and self.valid_from:
            qs = Tariff.objects.filter(
                tenant_id=self.tenant_id,
                contract_id=self.contract_id,
                code_id=self.code_id,
                unit_code=unit,
            )
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if self.valid_to is not None:
                qs = qs.filter(valid_from__lte=self.valid_to)
            qs = qs.filter(Q(valid_to__isnull=True) | Q(valid_to__gte=self.valid_from))
            if qs.exists():
                errors['valid_from'] = (
                    'Existe otra tarifa activa superpuesta para el mismo contrato, código y unidad (DB-12).'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.contract.reference} {self.code.code}: {self.unit_price}'


class Invoice(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Prefactura / Borrador'
        ISSUING = 'issuing', 'En emisión'
        VALIDATED = 'validated', 'Validada'
        REJECTED = 'rejected', 'Rechazada'
        UNCERTAIN = 'uncertain', 'Estado incierto'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='invoices',
    )
    payer = models.ForeignKey(
        'patients.Payer',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoices',
    )
    contract = models.ForeignKey(
        Contract,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoices',
    )
    invoice_number = models.CharField(max_length=80, null=True, blank=True)
    currency = models.CharField(max_length=3, default='COP')
    total_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    issue_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.DRAFT)
    cufe = models.CharField(max_length=150, null=True, blank=True)
    xml_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_xmls',
    )
    response_document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_responses',
    )
    buyer_snapshot_required = models.BooleanField(default=True)
    regulatory_release_id = models.UUIDField(null=True, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'invoice'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['tenant', 'status', 'issue_date'], name='ix_invoice_tenant_st_date'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_invoice_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'invoice_number'],
                condition=Q(invoice_number__isnull=False),
                name='uq_invoice_tenant_number',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'cufe'],
                condition=Q(cufe__isnull=False),
                name='uq_invoice_tenant_cufe',
            ),
            models.CheckConstraint(
                condition=Q(total_amount__gte=Decimal(0)),
                name='ck_invoice_total_non_neg',
            ),
        ]

    @property
    def is_locked(self) -> bool:
        return self.status != self.Status.DRAFT

    def clean(self):
        super().clean()
        errors = {}
        if self.payer_id and self.payer.tenant_id != self.tenant_id:
            errors['payer'] = 'El pagador no pertenece al tenant.'
        if self.contract_id:
            if self.contract.tenant_id != self.tenant_id:
                errors['contract'] = 'El contrato no pertenece al tenant.'
            elif self.payer_id and self.contract.payer_id and self.contract.payer_id != self.payer_id:
                errors['contract'] = 'El contrato corresponde a otro pagador.'
        if self.xml_document_id and self.xml_document.tenant_id != self.tenant_id:
            errors['xml_document'] = 'El documento XML no pertenece al tenant.'
        if self.response_document_id and self.response_document.tenant_id != self.tenant_id:
            errors['response_document'] = 'El documento de respuesta no pertenece al tenant.'
        if self.total_amount is not None and self.total_amount < 0:
            errors['total_amount'] = 'El total facturado no puede ser negativo.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.currency = (self.currency or 'COP').strip().upper()
        if self.invoice_number is not None:
            self.invoice_number = self.invoice_number.strip().upper() or None
        if self.cufe is not None:
            self.cufe = self.cufe.strip() or None
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.is_locked:
            raise PermissionDenied('Una factura emitida no puede eliminarse; emita nota de ajuste (DB-13).')
        super().delete(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.invoice_number or "BORRADOR"} ({self.status})'


class InvoiceParty(models.Model):
    class PartyRole(models.TextChoices):
        ISSUER = 'issuer', 'Emisor'
        BUYER = 'buyer', 'Adquirente / Comprador'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='invoice_parties',
    )
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name='parties',
    )
    party_role = models.CharField(max_length=25, choices=PartyRole.choices)
    id_type = models.CharField(max_length=20)
    id_value = models.CharField(max_length=60)
    legal_name = models.CharField(max_length=250)
    address_snapshot = models.JSONField(null=True, blank=True)
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_parties',
    )
    payer = models.ForeignKey(
        'patients.Payer',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_parties',
    )

    class Meta:
        db_table = 'invoice_party'
        ordering = ['party_role']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_invoice_party_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'invoice', 'party_role'],
                name='uq_invoice_party_tenant_inv_role',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.invoice_id and self.invoice.tenant_id != self.tenant_id:
            errors['invoice'] = 'La factura no pertenece al tenant.'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente no pertenece al tenant.'
        if self.payer_id and self.payer.tenant_id != self.tenant_id:
            errors['payer'] = 'El pagador no pertenece al tenant.'
        if self.pk and InvoiceParty.objects.filter(pk=self.pk).exists():
            previous = InvoiceParty.objects.select_related('invoice').get(pk=self.pk)
            if previous.invoice.is_locked:
                raise PermissionDenied(
                    'Los snapshots de emisor y comprador son inmutables tras emitir la factura (DB-13).'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.invoice.is_locked:
            raise PermissionDenied('No puede eliminarse un snapshot de factura emitida (DB-13).')
        super().delete(*args, **kwargs)


class InvoiceItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='invoice_items',
    )
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name='items',
    )
    tariff = models.ForeignKey(
        Tariff,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_items',
    )
    code = models.ForeignKey(
        'terminology.CatalogItem',
        on_delete=models.PROTECT,
        related_name='invoice_items',
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_code = models.CharField(max_length=30)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4)
    discount_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    net_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    service_period_start = models.DateField(null=True, blank=True)
    service_period_end = models.DateField(null=True, blank=True)
    patient = models.ForeignKey(
        'patients.Patient',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_items',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'invoice_item'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_invoice_item_tenant_id'),
            models.CheckConstraint(
                condition=Q(quantity__gt=Decimal(0)),
                name='ck_invoice_item_qty_positive',
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gte=Decimal(0)),
                name='ck_invoice_item_price_non_neg',
            ),
            models.CheckConstraint(
                condition=Q(discount_amount__gte=Decimal(0))
                & Q(tax_amount__gte=Decimal(0))
                & Q(net_amount__gte=Decimal(0)),
                name='ck_invoice_item_amounts_non_neg',
            ),
        ]

    def compute_net_amount(self) -> Decimal:
        gross = (self.quantity * self.unit_price) - self.discount_amount + self.tax_amount
        return gross.quantize(Decimal('0.01'))

    def clean(self):
        super().clean()
        errors = {}
        if self.invoice_id:
            if self.invoice.tenant_id != self.tenant_id:
                errors['invoice'] = 'La factura no pertenece al tenant.'
            elif self.invoice.is_locked:
                raise PermissionDenied(
                    'No pueden crearse ni modificarse conceptos de una factura emitida (DB-13).'
                )
        if self.tariff_id and self.tariff.tenant_id != self.tenant_id:
            errors['tariff'] = 'La tarifa no pertenece al tenant.'
        if self.patient_id and self.patient.tenant_id != self.tenant_id:
            errors['patient'] = 'El paciente no pertenece al tenant.'
        if self.quantity is not None and self.quantity <= 0:
            errors['quantity'] = 'La cantidad facturada debe ser mayor a cero.'
        if self.unit_price is not None and self.unit_price < 0:
            errors['unit_price'] = 'El precio unitario no puede ser negativo.'
        if (
            self.service_period_start
            and self.service_period_end
            and self.service_period_end < self.service_period_start
        ):
            errors['service_period_end'] = 'El fin de periodo no puede preceder el inicio.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        if self.quantity is not None and self.unit_price is not None:
            self.net_amount = self.compute_net_amount()
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.invoice.is_locked:
            raise PermissionDenied('No pueden eliminarse conceptos de una factura emitida (DB-13).')
        super().delete(*args, **kwargs)


class InvoiceItemAllocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='invoice_item_allocations',
    )
    invoice_item = models.ForeignKey(
        InvoiceItem,
        on_delete=models.PROTECT,
        related_name='allocations',
    )
    service_delivery = models.ForeignKey(
        'orders.ServiceDelivery',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_allocations',
    )
    dispensation = models.ForeignKey(
        'orders.Dispensation',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='invoice_allocations',
    )
    allocated_quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_code = models.CharField(max_length=30)
    allocated_amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        db_table = 'invoice_item_allocation'
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['tenant', 'invoice_item'], name='ix_inv_alloc_tenant_item'),
            models.Index(fields=['tenant', 'service_delivery'], name='ix_inv_alloc_tenant_srv'),
            models.Index(fields=['tenant', 'dispensation'], name='ix_inv_alloc_tenant_disp'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_inv_item_alloc_tenant_id'),
            models.CheckConstraint(
                condition=(
                    Q(service_delivery__isnull=False, dispensation__isnull=True)
                    | Q(service_delivery__isnull=True, dispensation__isnull=False)
                ),
                name='ck_inv_alloc_xor_source',
            ),
            models.CheckConstraint(
                condition=Q(allocated_quantity__gt=Decimal(0)) & Q(allocated_amount__gte=Decimal(0)),
                name='ck_inv_alloc_qty_amount_valid',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        has_srv = self.service_delivery_id is not None
        has_disp = self.dispensation_id is not None
        if has_srv == has_disp:
            errors['service_delivery'] = (
                'Cada asignación debe referenciar exactamente una fuente: prestación O dispensación (DB-14).'
            )
        if self.invoice_item_id:
            if self.invoice_item.tenant_id != self.tenant_id:
                errors['invoice_item'] = 'El concepto de factura no pertenece al tenant.'
            elif self.invoice_item.invoice.is_locked:
                errors['invoice_item'] = 'No pueden agregarse asignaciones a una factura emitida (DB-13).'
        unit = (self.unit_code or '').strip().upper()
        if has_srv and not errors:
            srv = self.service_delivery
            if srv.tenant_id != self.tenant_id:
                errors['service_delivery'] = 'La prestación no pertenece al tenant.'
            elif srv.status != srv.Status.CONFIRMED or srv.reverses_id is not None:
                errors['service_delivery'] = 'Solo pueden asignarse prestaciones confirmadas no reversadas.'
            elif self.invoice_item.patient_id and srv.patient_id != self.invoice_item.patient_id:
                errors['service_delivery'] = 'La prestación pertenece a otro paciente (DB-14).'
            elif srv.unit_code != unit or self.invoice_item.unit_code != unit:
                errors['unit_code'] = 'La unidad de asignación debe coincidir con prestación y concepto (DB-14).'
            elif srv.code_id != self.invoice_item.code_id:
                errors['service_delivery'] = 'El código de la prestación debe coincidir con el concepto facturado (DB-14).'
        if has_disp and not errors:
            disp = self.dispensation
            if disp.tenant_id != self.tenant_id:
                errors['dispensation'] = 'La dispensación no pertenece al tenant.'
            elif disp.status != disp.Status.CONFIRMED or disp.reverses_id is not None:
                errors['dispensation'] = 'Solo pueden asignarse dispensaciones confirmadas no reversadas.'
            elif self.invoice_item.patient_id and disp.patient_id != self.invoice_item.patient_id:
                errors['dispensation'] = 'La dispensación pertenece a otro paciente (DB-14).'
            elif disp.unit_code != unit or self.invoice_item.unit_code != unit:
                errors['unit_code'] = 'La unidad de asignación debe coincidir con dispensación y concepto (DB-14).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.unit_code = (self.unit_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)


class BillingAdjustment(models.Model):
    class AdjustmentType(models.TextChoices):
        CREDIT = 'credit', 'Nota crédito'
        DEBIT = 'debit', 'Nota débito'
        OTHER = 'other', 'Otro ajuste'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        SUBMITTED = 'submitted', 'Enviado'
        VALIDATED = 'validated', 'Validado'
        REJECTED = 'rejected', 'Rechazado'
        UNCERTAIN = 'uncertain', 'Incierto'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='billing_adjustments',
    )
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name='adjustments',
    )
    adjustment_type = models.CharField(max_length=30, choices=AdjustmentType.choices)
    reason_code = models.CharField(max_length=30, null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    external_number = models.CharField(max_length=100, null=True, blank=True)
    external_identifier = models.CharField(max_length=150, null=True, blank=True)
    document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='billing_adjustments',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    issued_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'billing_adjustment'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_billing_adj_tenant_id'),
            models.CheckConstraint(
                condition=Q(amount__gte=Decimal(0)),
                name='ck_billing_adj_amount_non_neg',
            ),
        ]

    @property
    def is_locked(self) -> bool:
        return self.status != self.Status.DRAFT

    def clean(self):
        super().clean()
        errors = {}
        if self.invoice_id:
            if self.invoice.tenant_id != self.tenant_id:
                errors['invoice'] = 'La factura original no pertenece al tenant.'
            elif self.invoice.status == Invoice.Status.DRAFT:
                errors['invoice'] = 'Solo pueden emitirse ajustes sobre una factura emitida (DB-13/DB-16).'
        if self.document_id and self.document.tenant_id != self.tenant_id:
            errors['document'] = 'El soporte documental no pertenece al tenant.'
        if self.amount is not None and self.amount < 0:
            errors['amount'] = 'El importe del ajuste no puede ser negativo (DB-16).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class BillingAdjustmentItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='billing_adjustment_items',
    )
    adjustment = models.ForeignKey(
        BillingAdjustment,
        on_delete=models.PROTECT,
        related_name='items',
    )
    invoice_item = models.ForeignKey(
        InvoiceItem,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='adjustment_items',
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    unit_code = models.CharField(max_length=30, null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    reason_code = models.CharField(max_length=40, null=True, blank=True)

    class Meta:
        db_table = 'billing_adjustment_item'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_billing_adj_item_tenant_id'),
            models.CheckConstraint(
                condition=Q(amount__gte=Decimal(0)),
                name='ck_billing_adj_item_amt_non_neg',
            ),
            models.CheckConstraint(
                condition=Q(quantity__isnull=True) | Q(quantity__gt=Decimal(0)),
                name='ck_billing_adj_item_qty_pos',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.adjustment_id:
            if self.adjustment.tenant_id != self.tenant_id:
                errors['adjustment'] = 'El ajuste no pertenece al tenant.'
            elif self.adjustment.is_locked:
                raise PermissionDenied('Un ajuste definitivo es inmutable (DB-16).')
        if self.invoice_item_id:
            if self.invoice_item.tenant_id != self.tenant_id:
                errors['invoice_item'] = 'El concepto de factura no pertenece al tenant.'
            elif self.adjustment_id and self.invoice_item.invoice_id != self.adjustment.invoice_id:
                errors['invoice_item'] = (
                    'El detalle del ajuste debe pertenecer a la factura original (DB-16).'
                )
        if self.amount is not None and self.amount < 0:
            errors['amount'] = 'El monto del detalle de ajuste no puede ser negativo (DB-16).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.unit_code:
            self.unit_code = self.unit_code.strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)


class Filing(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        FILED = 'filed', 'Radicada'
        RETURNED = 'returned', 'Devuelta'
        ACCEPTED = 'accepted', 'Aceptada'
        UNKNOWN = 'unknown', 'Desconocida'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='filings',
    )
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name='filings',
    )
    reference = models.CharField(max_length=100, null=True, blank=True)
    filed_at = models.DateTimeField(null=True, blank=True)
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='filings',
    )
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.PENDING)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'filing'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_filing_tenant_id'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.invoice_id:
            if self.invoice.tenant_id != self.tenant_id:
                errors['invoice'] = 'La factura no pertenece al tenant.'
            elif self.invoice.status == Invoice.Status.DRAFT:
                errors['invoice'] = 'No puede radicarse una factura en borrador.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El comprobante no pertenece al tenant.'
        if self.status == self.Status.FILED and not self.evidence_id and not (self.reference or '').strip():
            errors['reference'] = 'No se puede afirmar radicación sin comprobante ni número de radicado.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Claim(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Abierta'
        ANSWERED = 'answered', 'Respondida'
        SETTLED = 'settled', 'Conciliada'
        REJECTED = 'rejected', 'Rechazada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='claims',
    )
    filing = models.ForeignKey(
        Filing,
        on_delete=models.PROTECT,
        related_name='claims',
    )
    invoice_item = models.ForeignKey(
        InvoiceItem,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='claims',
    )
    cause_code = models.CharField(max_length=40)
    disputed_amount = models.DecimalField(max_digits=18, decimal_places=2)
    received_at = models.DateTimeField(default=timezone.now)
    due_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.OPEN)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'claim'
        ordering = ['-received_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_claim_tenant_id'),
            models.CheckConstraint(
                condition=Q(disputed_amount__gt=Decimal(0)),
                name='ck_claim_disputed_positive',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.filing_id and self.filing.tenant_id != self.tenant_id:
            errors['filing'] = 'La radicación no pertenece al tenant.'
        if self.invoice_item_id:
            if self.invoice_item.tenant_id != self.tenant_id:
                errors['invoice_item'] = 'El concepto no pertenece al tenant.'
            elif self.filing_id and self.invoice_item.invoice_id != self.filing.invoice_id:
                errors['invoice_item'] = 'El concepto objetado debe pertenecer a la factura radicada.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.cause_code = (self.cause_code or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)


class ClaimResponse(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        SENT = 'sent', 'Enviada'
        ACKNOWLEDGED = 'acknowledged', 'Acusada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='claim_responses',
    )
    claim = models.ForeignKey(
        Claim,
        on_delete=models.PROTECT,
        related_name='responses',
    )
    response_text = models.TextField()
    document = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='claim_responses',
    )
    responded_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'claim_response'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_claim_response_tenant_id'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.claim_id and self.claim.tenant_id != self.tenant_id:
            errors['claim'] = 'La glosa no pertenece al tenant.'
        if self.document_id and self.document.tenant_id != self.tenant_id:
            errors['document'] = 'La evidencia no pertenece al tenant.'
        if self.pk and ClaimResponse.objects.filter(pk=self.pk).exists():
            previous = ClaimResponse.objects.get(pk=self.pk)
            if previous.status in (self.Status.SENT, self.Status.ACKNOWLEDGED):
                raise PermissionDenied(
                    'Una respuesta de glosa enviada es inmutable; cree una nueva versión.'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Receivable(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Abierta'
        PARTIAL = 'partial', 'Pago parcial'
        PAID = 'paid', 'Pagada'
        ADJUSTED = 'adjusted', 'Ajustada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='receivables',
    )
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name='receivables',
    )
    initial_amount = models.DecimalField(max_digits=18, decimal_places=2)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.OPEN)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'receivable'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_receivable_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'invoice'],
                name='uq_receivable_tenant_invoice',
            ),
            models.CheckConstraint(
                condition=Q(initial_amount__gte=Decimal(0)),
                name='ck_receivable_initial_non_neg',
            ),
        ]

    def clean(self):
        super().clean()
        if self.invoice_id and self.invoice.tenant_id != self.tenant_id:
            raise ValidationError({'invoice': 'La factura no pertenece al tenant.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Payment(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = 'confirmed', 'Confirmado'
        REVERSED = 'reversed', 'Reversado'
        UNVERIFIED = 'unverified', 'No verificado'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='payments',
    )
    payer = models.ForeignKey(
        'patients.Payer',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='payments',
    )
    reference = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    paid_at = models.DateTimeField(default=timezone.now)
    evidence = models.ForeignKey(
        'documents.Document',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='payments',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'payment'
        ordering = ['-paid_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_payment_tenant_id'),
            models.UniqueConstraint(
                fields=['tenant', 'payer', 'reference'],
                condition=Q(payer__isnull=False),
                name='uq_payment_tenant_payer_ref',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal(0)),
                name='ck_payment_amount_positive',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.payer_id and self.payer.tenant_id != self.tenant_id:
            errors['payer'] = 'El pagador no pertenece al tenant.'
        if self.evidence_id and self.evidence.tenant_id != self.tenant_id:
            errors['evidence'] = 'El comprobante no pertenece al tenant.'
        if self.amount is not None and self.amount <= 0:
            errors['amount'] = 'El valor del pago debe ser positivo (DB-24).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.reference = (self.reference or '').strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)


class PaymentAllocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='payment_allocations',
    )
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name='allocations',
    )
    receivable = models.ForeignKey(
        Receivable,
        on_delete=models.PROTECT,
        related_name='allocations',
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        db_table = 'payment_allocation'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'id'], name='uq_payment_alloc_tenant_id'),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal(0)),
                name='ck_payment_alloc_amount_pos',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.payment_id and self.payment.tenant_id != self.tenant_id:
            errors['payment'] = 'El pago no pertenece al tenant.'
        if self.receivable_id and self.receivable.tenant_id != self.tenant_id:
            errors['receivable'] = 'La cuenta por cobrar no pertenece al tenant.'
        if self.amount is not None and self.amount <= 0:
            errors['amount'] = 'El valor imputado debe ser positivo (DB-24).'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
