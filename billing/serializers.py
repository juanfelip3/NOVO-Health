from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    BillingAdjustment,
    BillingAdjustmentItem,
    Claim,
    ClaimResponse,
    Contract,
    Filing,
    Invoice,
    InvoiceItem,
    InvoiceItemAllocation,
    InvoiceParty,
    Payment,
    PaymentAllocation,
    Receivable,
    Tariff,
)
from .services import compute_receivable_balance


class ContractSerializer(serializers.ModelSerializer):
    payer_name = serializers.CharField(source='payer.name', read_only=True, default=None)

    class Meta:
        model = Contract
        fields = (
            'id',
            'payer',
            'payer_name',
            'reference',
            'modality',
            'valid_from',
            'valid_to',
            'cucon',
            'document',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'payer_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Contract(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            payer=attrs.get('payer', getattr(self.instance, 'payer', None)),
            reference=attrs.get('reference', getattr(self.instance, 'reference', '')),
            modality=attrs.get('modality', getattr(self.instance, 'modality', Contract.Modality.EVENT)),
            valid_from=attrs.get('valid_from', getattr(self.instance, 'valid_from', None)),
            valid_to=attrs.get('valid_to', getattr(self.instance, 'valid_to', None)),
            document=attrs.get('document', getattr(self.instance, 'document', None)),
            status=attrs.get('status', getattr(self.instance, 'status', Contract.Status.ACTIVE)),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class TariffSerializer(serializers.ModelSerializer):
    contract_reference = serializers.CharField(source='contract.reference', read_only=True)
    code_value = serializers.CharField(source='code.code', read_only=True)
    code_label = serializers.CharField(source='code.label', read_only=True)

    class Meta:
        model = Tariff
        fields = (
            'id',
            'contract',
            'contract_reference',
            'code',
            'code_value',
            'code_label',
            'unit_code',
            'unit_price',
            'valid_from',
            'valid_to',
            'version',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'contract_reference',
            'code_value',
            'code_label',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Tariff(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            contract=attrs.get('contract', getattr(self.instance, 'contract', None)),
            code=attrs.get('code', getattr(self.instance, 'code', None)),
            unit_code=attrs.get('unit_code', getattr(self.instance, 'unit_code', '')),
            unit_price=attrs.get('unit_price', getattr(self.instance, 'unit_price', Decimal(0))),
            valid_from=attrs.get('valid_from', getattr(self.instance, 'valid_from', None)),
            valid_to=attrs.get('valid_to', getattr(self.instance, 'valid_to', None)),
            version=attrs.get('version', getattr(self.instance, 'version', 1)),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class InvoicePartySerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceParty
        fields = (
            'id',
            'invoice',
            'party_role',
            'id_type',
            'id_value',
            'legal_name',
            'address_snapshot',
            'patient',
            'payer',
            'created_at',
        )
        read_only_fields = ('id', 'created_at')


class InvoiceItemSerializer(serializers.ModelSerializer):
    code_value = serializers.CharField(source='code.code', read_only=True)
    code_label = serializers.CharField(source='code.label', read_only=True)
    patient_name = serializers.CharField(source='patient.full_name', read_only=True, default=None)

    class Meta:
        model = InvoiceItem
        fields = (
            'id',
            'invoice',
            'tariff',
            'code',
            'code_value',
            'code_label',
            'quantity',
            'unit_code',
            'unit_price',
            'discount_amount',
            'tax_amount',
            'net_amount',
            'service_period_start',
            'service_period_end',
            'patient',
            'patient_name',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'code_value',
            'code_label',
            'net_amount',
            'patient_name',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = InvoiceItem(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            invoice=attrs.get('invoice', getattr(self.instance, 'invoice', None)),
            tariff=attrs.get('tariff', getattr(self.instance, 'tariff', None)),
            code=attrs.get('code', getattr(self.instance, 'code', None)),
            quantity=attrs.get('quantity', getattr(self.instance, 'quantity', None)),
            unit_code=attrs.get('unit_code', getattr(self.instance, 'unit_code', '')),
            unit_price=attrs.get('unit_price', getattr(self.instance, 'unit_price', None)),
            discount_amount=attrs.get(
                'discount_amount', getattr(self.instance, 'discount_amount', Decimal('0.00'))
            ),
            tax_amount=attrs.get(
                'tax_amount', getattr(self.instance, 'tax_amount', Decimal('0.00'))
            ),
            service_period_start=attrs.get(
                'service_period_start', getattr(self.instance, 'service_period_start', None)
            ),
            service_period_end=attrs.get(
                'service_period_end', getattr(self.instance, 'service_period_end', None)
            ),
            patient=attrs.get('patient', getattr(self.instance, 'patient', None)),
        )
        try:
            candidate.clean()
        except PermissionDenied as exc:
            raise serializers.ValidationError({'invoice': str(exc)}) from exc
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class InvoiceSerializer(serializers.ModelSerializer):
    payer_name = serializers.CharField(source='payer.name', read_only=True, default=None)
    contract_reference = serializers.CharField(
        source='contract.reference', read_only=True, default=None
    )
    items = InvoiceItemSerializer(many=True, read_only=True)
    parties = InvoicePartySerializer(many=True, read_only=True)

    class Meta:
        model = Invoice
        fields = (
            'id',
            'payer',
            'payer_name',
            'contract',
            'contract_reference',
            'invoice_number',
            'currency',
            'total_amount',
            'issue_date',
            'status',
            'cufe',
            'xml_document',
            'response_document',
            'buyer_snapshot_required',
            'regulatory_release_id',
            'issued_at',
            'items',
            'parties',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'payer_name',
            'contract_reference',
            'invoice_number',
            'total_amount',
            'status',
            'cufe',
            'issued_at',
            'items',
            'parties',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        if self.instance is not None and self.instance.is_locked:
            raise serializers.ValidationError(
                {'status': 'Una factura emitida no puede editarse; utilice notas de ajuste (DB-13).'}
            )
        candidate = Invoice(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            payer=attrs.get('payer', getattr(self.instance, 'payer', None)),
            contract=attrs.get('contract', getattr(self.instance, 'contract', None)),
            currency=attrs.get('currency', getattr(self.instance, 'currency', 'COP')),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class BuyerSnapshotInputSerializer(serializers.Serializer):
    id_type = serializers.CharField(max_length=20)
    id_value = serializers.CharField(max_length=60)
    legal_name = serializers.CharField(max_length=250)
    address_snapshot = serializers.JSONField(required=False, allow_null=True)


class IssueInvoiceSerializer(serializers.Serializer):
    buyer_snapshot = BuyerSnapshotInputSerializer(required=False, allow_null=True)
    due_days = serializers.IntegerField(min_value=0, max_value=365, default=30)


class InvoiceItemAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceItemAllocation
        fields = (
            'id',
            'invoice_item',
            'service_delivery',
            'dispensation',
            'allocated_quantity',
            'unit_code',
            'allocated_amount',
            'created_at',
        )
        read_only_fields = ('id', 'created_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = InvoiceItemAllocation(
            tenant=tenant,
            invoice_item=attrs.get('invoice_item'),
            service_delivery=attrs.get('service_delivery'),
            dispensation=attrs.get('dispensation'),
            allocated_quantity=attrs.get('allocated_quantity'),
            unit_code=attrs.get('unit_code', ''),
            allocated_amount=attrs.get('allocated_amount'),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class BillingAdjustmentItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = BillingAdjustmentItem
        fields = (
            'id',
            'adjustment',
            'invoice_item',
            'quantity',
            'unit_code',
            'amount',
            'reason_code',
            'created_at',
        )
        read_only_fields = ('id', 'created_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = BillingAdjustmentItem(
            tenant=tenant,
            adjustment=attrs.get('adjustment'),
            invoice_item=attrs.get('invoice_item'),
            quantity=attrs.get('quantity'),
            unit_code=attrs.get('unit_code'),
            amount=attrs.get('amount'),
            reason_code=attrs.get('reason_code'),
        )
        try:
            candidate.clean()
        except PermissionDenied as exc:
            raise serializers.ValidationError({'adjustment': str(exc)}) from exc
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class BillingAdjustmentSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source='invoice.invoice_number', read_only=True)
    items = BillingAdjustmentItemSerializer(many=True, read_only=True)

    class Meta:
        model = BillingAdjustment
        fields = (
            'id',
            'invoice',
            'invoice_number',
            'adjustment_type',
            'reason_code',
            'amount',
            'external_number',
            'external_identifier',
            'document',
            'status',
            'issued_at',
            'items',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'invoice_number',
            'status',
            'issued_at',
            'items',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = BillingAdjustment(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            invoice=attrs.get('invoice', getattr(self.instance, 'invoice', None)),
            adjustment_type=attrs.get(
                'adjustment_type',
                getattr(self.instance, 'adjustment_type', BillingAdjustment.AdjustmentType.CREDIT),
            ),
            amount=attrs.get('amount', getattr(self.instance, 'amount', Decimal('0.00'))),
            document=attrs.get('document', getattr(self.instance, 'document', None)),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class FilingSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source='invoice.invoice_number', read_only=True)

    class Meta:
        model = Filing
        fields = (
            'id',
            'invoice',
            'invoice_number',
            'reference',
            'filed_at',
            'evidence',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'invoice_number', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Filing(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            invoice=attrs.get('invoice', getattr(self.instance, 'invoice', None)),
            reference=attrs.get('reference', getattr(self.instance, 'reference', None)),
            evidence=attrs.get('evidence', getattr(self.instance, 'evidence', None)),
            status=attrs.get('status', getattr(self.instance, 'status', Filing.Status.PENDING)),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class ClaimSerializer(serializers.ModelSerializer):
    filing_reference = serializers.CharField(source='filing.reference', read_only=True)

    class Meta:
        model = Claim
        fields = (
            'id',
            'filing',
            'filing_reference',
            'invoice_item',
            'cause_code',
            'disputed_amount',
            'received_at',
            'due_at',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'filing_reference', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Claim(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            filing=attrs.get('filing', getattr(self.instance, 'filing', None)),
            invoice_item=attrs.get('invoice_item', getattr(self.instance, 'invoice_item', None)),
            cause_code=attrs.get('cause_code', getattr(self.instance, 'cause_code', '')),
            disputed_amount=attrs.get(
                'disputed_amount', getattr(self.instance, 'disputed_amount', Decimal('0.01'))
            ),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class ClaimResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = ClaimResponse
        fields = (
            'id',
            'claim',
            'response_text',
            'document',
            'responded_at',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = ClaimResponse(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            claim=attrs.get('claim', getattr(self.instance, 'claim', None)),
            response_text=attrs.get('response_text', getattr(self.instance, 'response_text', '')),
            document=attrs.get('document', getattr(self.instance, 'document', None)),
            status=attrs.get('status', getattr(self.instance, 'status', ClaimResponse.Status.DRAFT)),
        )
        try:
            candidate.clean()
        except PermissionDenied as exc:
            raise serializers.ValidationError({'status': str(exc)}) from exc
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class ReceivableSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source='invoice.invoice_number', read_only=True)
    payer_name = serializers.CharField(source='invoice.payer.name', read_only=True, default=None)
    balance_amount = serializers.SerializerMethodField()

    class Meta:
        model = Receivable
        fields = (
            'id',
            'invoice',
            'invoice_number',
            'payer_name',
            'initial_amount',
            'balance_amount',
            'due_date',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = fields

    def get_balance_amount(self, obj: Receivable) -> str:
        return str(compute_receivable_balance(obj))


class IssueInvoiceResponseSerializer(serializers.Serializer):
    invoice = InvoiceSerializer()
    receivable = ReceivableSerializer()


class PaymentSerializer(serializers.ModelSerializer):
    payer_name = serializers.CharField(source='payer.name', read_only=True, default=None)

    class Meta:
        model = Payment
        fields = (
            'id',
            'payer',
            'payer_name',
            'reference',
            'amount',
            'paid_at',
            'evidence',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'payer_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Payment(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            payer=attrs.get('payer', getattr(self.instance, 'payer', None)),
            reference=attrs.get('reference', getattr(self.instance, 'reference', '')),
            amount=attrs.get('amount', getattr(self.instance, 'amount', Decimal('0.01'))),
            evidence=attrs.get('evidence', getattr(self.instance, 'evidence', None)),
            status=attrs.get('status', getattr(self.instance, 'status', Payment.Status.CONFIRMED)),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class PaymentAllocationSerializer(serializers.ModelSerializer):
    payment_reference = serializers.CharField(source='payment.reference', read_only=True)
    invoice_number = serializers.CharField(source='receivable.invoice.invoice_number', read_only=True)

    class Meta:
        model = PaymentAllocation
        fields = (
            'id',
            'payment',
            'payment_reference',
            'receivable',
            'invoice_number',
            'amount',
            'created_at',
        )
        read_only_fields = ('id', 'payment_reference', 'invoice_number', 'created_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = PaymentAllocation(
            tenant=tenant,
            payment=attrs.get('payment'),
            receivable=attrs.get('receivable'),
            amount=attrs.get('amount'),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs
