from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    Authorization,
    Dispensation,
    ExternalIdentifier,
    MedicalOrder,
    OrderItem,
    ServiceDelivery,
    SourceSystem,
)


class OrderItemSerializer(serializers.ModelSerializer):
    code_value = serializers.CharField(source='code.code', read_only=True)
    code_label = serializers.CharField(source='code.label', read_only=True)
    catalog_key = serializers.CharField(source='code.release.catalog_key', read_only=True)
    patient_id = serializers.UUIDField(source='order.encounter.patient_id', read_only=True)
    patient_name = serializers.CharField(source='order.encounter.patient.full_name', read_only=True)

    class Meta:
        model = OrderItem
        fields = (
            'id',
            'order',
            'patient_id',
            'patient_name',
            'code',
            'code_value',
            'code_label',
            'catalog_key',
            'kind',
            'quantity',
            'unit_code',
            'dosage_instructions',
            'expected_at',
            'status',
            'instructions_schema_version',
            'instructions_data',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'patient_id',
            'patient_name',
            'code_value',
            'code_label',
            'catalog_key',
            'status',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = OrderItem(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            order=attrs.get('order', getattr(self.instance, 'order', None)),
            code=attrs.get('code', getattr(self.instance, 'code', None)),
            kind=attrs.get('kind', getattr(self.instance, 'kind', OrderItem.Kind.SERVICE)),
            quantity=attrs.get('quantity', getattr(self.instance, 'quantity', None)),
            unit_code=attrs.get('unit_code', getattr(self.instance, 'unit_code', '')),
            dosage_instructions=attrs.get(
                'dosage_instructions', getattr(self.instance, 'dosage_instructions', None)
            ),
            instructions_data=attrs.get(
                'instructions_data', getattr(self.instance, 'instructions_data', None)
            ),
            status=getattr(self.instance, 'status', OrderItem.Status.ACTIVE),
        )
        try:
            candidate.clean()
        except PermissionDenied as exc:
            raise serializers.ValidationError({'order': str(exc)}) from exc
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class MedicalOrderSerializer(serializers.ModelSerializer):
    patient_id = serializers.UUIDField(source='encounter.patient_id', read_only=True)
    patient_name = serializers.CharField(source='encounter.patient.full_name', read_only=True)
    author_name = serializers.CharField(source='author.display_name', read_only=True)
    items = OrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = MedicalOrder
        fields = (
            'id',
            'encounter',
            'patient_id',
            'patient_name',
            'author',
            'author_name',
            'issued_at',
            'status',
            'previous_order',
            'cancelled_at',
            'cancellation_reason',
            'cancelled_by',
            'items',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'patient_id',
            'patient_name',
            'author_name',
            'issued_at',
            'status',
            'cancelled_at',
            'cancellation_reason',
            'cancelled_by',
            'items',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = MedicalOrder(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            encounter=attrs.get('encounter', getattr(self.instance, 'encounter', None)),
            author=attrs.get('author', getattr(self.instance, 'author', None)),
            previous_order=attrs.get('previous_order', getattr(self.instance, 'previous_order', None)),
            status=getattr(self.instance, 'status', MedicalOrder.Status.DRAFT),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class CancelOrderSerializer(serializers.Serializer):
    reason = serializers.CharField(min_length=3)


class SupersedeOrderSerializer(serializers.Serializer):
    author = serializers.UUIDField(required=False)


class AuthorizationSerializer(serializers.ModelSerializer):
    payer_name = serializers.CharField(source='payer.name', read_only=True, default=None)

    class Meta:
        model = Authorization
        fields = (
            'id',
            'order_item',
            'payer',
            'payer_name',
            'reference',
            'quantity',
            'unit_code',
            'valid_from',
            'valid_to',
            'status',
            'evidence',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'payer_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Authorization(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            order_item=attrs.get('order_item', getattr(self.instance, 'order_item', None)),
            payer=attrs.get('payer', getattr(self.instance, 'payer', None)),
            valid_from=attrs.get('valid_from', getattr(self.instance, 'valid_from', None)),
            valid_to=attrs.get('valid_to', getattr(self.instance, 'valid_to', None)),
            evidence=attrs.get('evidence', getattr(self.instance, 'evidence', None)),
            status=attrs.get('status', getattr(self.instance, 'status', Authorization.Status.PENDING)),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class SourceSystemSerializer(serializers.ModelSerializer):
    class Meta:
        model = SourceSystem
        fields = (
            'id',
            'name',
            'source_type',
            'external_namespace',
            'active',
            'contract_ref',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')


class ExternalIdentifierSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source='source.name', read_only=True)

    class Meta:
        model = ExternalIdentifier
        fields = (
            'id',
            'source',
            'source_name',
            'entity_type',
            'internal_id',
            'external_id',
            'verified_at',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'source_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        source = attrs.get('source', getattr(self.instance, 'source', None))
        if source is not None and source.tenant_id != tenant.id:
            raise serializers.ValidationError({'source': 'El sistema fuente no pertenece al tenant.'})
        return attrs


class ServiceDeliverySerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    code_value = serializers.CharField(source='code.code', read_only=True)
    code_label = serializers.CharField(source='code.label', read_only=True)
    source_name = serializers.CharField(source='source.name', read_only=True)

    class Meta:
        model = ServiceDelivery
        fields = (
            'id',
            'encounter',
            'patient',
            'patient_name',
            'order_item',
            'code',
            'code_value',
            'code_label',
            'quantity',
            'unit_code',
            'performed_at',
            'source',
            'source_name',
            'evidence',
            'status',
            'recorded_at',
            'recorded_by',
            'reverses',
            'external_event_key',
            'created_at',
        )
        read_only_fields = (
            'id',
            'patient_name',
            'code_value',
            'code_label',
            'source_name',
            'recorded_at',
            'recorded_by',
            'reverses',
            'created_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = ServiceDelivery(
            tenant=tenant,
            encounter=attrs.get('encounter'),
            patient=attrs.get('patient'),
            order_item=attrs.get('order_item'),
            code=attrs.get('code'),
            quantity=attrs.get('quantity'),
            unit_code=attrs.get('unit_code', ''),
            source=attrs.get('source'),
            evidence=attrs.get('evidence'),
            status=attrs.get('status', ServiceDelivery.Status.CONFIRMED),
            external_event_key=attrs.get('external_event_key'),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class DispensationSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    medication_code_value = serializers.CharField(source='medication_code.code', read_only=True)
    medication_code_label = serializers.CharField(source='medication_code.label', read_only=True)
    source_name = serializers.CharField(source='source.name', read_only=True)

    class Meta:
        model = Dispensation
        fields = (
            'id',
            'order_item',
            'patient',
            'patient_name',
            'medication_code',
            'medication_code_value',
            'medication_code_label',
            'source',
            'source_name',
            'quantity',
            'unit_code',
            'dispensed_at',
            'lot_ref',
            'evidence',
            'status',
            'recorded_at',
            'recorded_by',
            'reverses',
            'external_event_key',
            'created_at',
        )
        read_only_fields = (
            'id',
            'patient_name',
            'medication_code_value',
            'medication_code_label',
            'source_name',
            'recorded_at',
            'recorded_by',
            'reverses',
            'created_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Dispensation(
            tenant=tenant,
            order_item=attrs.get('order_item'),
            source=attrs.get('source'),
            quantity=attrs.get('quantity'),
            unit_code=attrs.get('unit_code', ''),
            evidence=attrs.get('evidence'),
            status=attrs.get('status', Dispensation.Status.CONFIRMED),
            external_event_key=attrs.get('external_event_key'),
            patient=attrs.get('patient'),
            medication_code=attrs.get('medication_code'),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs
