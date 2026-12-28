from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    AlertAction,
    CareAlert,
    CareJourney,
    CareRequirement,
    CareRequirementEvidence,
    MetricSnapshot,
    Reconciliation,
    ReconciliationEvidence,
    SourceCoverage,
    TraceEvent,
)

SMALL_CELL_THRESHOLD = Decimal(5)


class SourceCoverageSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source='source.name', read_only=True)

    class Meta:
        model = SourceCoverage
        fields = (
            'id',
            'source',
            'source_name',
            'data_kind',
            'period_start',
            'period_end',
            'scope',
            'coverage_status',
            'observed_at',
            'evidence',
            'created_at',
        )
        read_only_fields = ('id', 'source_name', 'created_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = SourceCoverage(
            tenant=tenant,
            source=attrs.get('source'),
            data_kind=attrs.get('data_kind'),
            period_start=attrs.get('period_start'),
            period_end=attrs.get('period_end'),
            scope=attrs.get('scope', {}),
            coverage_status=attrs.get('coverage_status', SourceCoverage.CoverageStatus.UNKNOWN),
            evidence=attrs.get('evidence'),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class CareRequirementEvidenceSerializer(serializers.ModelSerializer):
    verified_by_email = serializers.EmailField(
        source='verified_by.user.email', read_only=True, default=None
    )

    class Meta:
        model = CareRequirementEvidence
        fields = (
            'id',
            'requirement',
            'service_delivery',
            'dispensation',
            'quantity',
            'unit_code',
            'status',
            'verified_by',
            'verified_by_email',
            'verified_at',
            'reason',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'status',
            'verified_by',
            'verified_by_email',
            'verified_at',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = CareRequirementEvidence(
            tenant=tenant,
            requirement=attrs.get('requirement'),
            service_delivery=attrs.get('service_delivery'),
            dispensation=attrs.get('dispensation'),
            quantity=attrs.get('quantity'),
            unit_code=attrs.get('unit_code', ''),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class CareRequirementSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='journey.patient.full_name', read_only=True)
    code_value = serializers.CharField(source='order_item.code.code', read_only=True)
    code_label = serializers.CharField(source='order_item.code.label', read_only=True)
    verified_quantity = serializers.SerializerMethodField()
    evidences = CareRequirementEvidenceSerializer(many=True, read_only=True)

    class Meta:
        model = CareRequirement
        fields = (
            'id',
            'journey',
            'patient_name',
            'order_item',
            'code_value',
            'code_label',
            'expected_quantity',
            'verified_quantity',
            'unit_code',
            'due_at',
            'coverage_status',
            'status',
            'opened_at',
            'closed_at',
            'status_reason',
            'evidences',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'patient_name',
            'code_value',
            'code_label',
            'verified_quantity',
            'status',
            'status_reason',
            'evidences',
            'created_at',
            'updated_at',
        )

    def get_verified_quantity(self, obj: CareRequirement) -> str:
        total = sum(
            (e.quantity for e in obj.evidences.all() if e.status == CareRequirementEvidence.Status.VERIFIED),
            Decimal(0),
        )
        return str(total)

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = CareRequirement(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            journey=attrs.get('journey', getattr(self.instance, 'journey', None)),
            order_item=attrs.get('order_item', getattr(self.instance, 'order_item', None)),
            expected_quantity=attrs.get(
                'expected_quantity', getattr(self.instance, 'expected_quantity', Decimal(1))
            ),
            unit_code=attrs.get('unit_code', getattr(self.instance, 'unit_code', '')),
            coverage_status=attrs.get(
                'coverage_status',
                getattr(self.instance, 'coverage_status', CareRequirement.CoverageStatus.UNKNOWN),
            ),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class CareJourneySerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    requirements = CareRequirementSerializer(many=True, read_only=True)

    class Meta:
        model = CareJourney
        fields = (
            'id',
            'patient',
            'patient_name',
            'encounter',
            'title',
            'started_at',
            'status',
            'requirements',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'patient_name', 'requirements', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = CareJourney(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            patient=attrs.get('patient', getattr(self.instance, 'patient', None)),
            encounter=attrs.get('encounter', getattr(self.instance, 'encounter', None)),
            title=attrs.get('title', getattr(self.instance, 'title', '')),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class TraceEventSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source='source.name', read_only=True)

    class Meta:
        model = TraceEvent
        fields = (
            'id',
            'journey',
            'requirement',
            'domain_event_id',
            'source',
            'source_name',
            'event_type',
            'occurred_at',
            'reference_type',
            'reference_id',
            'evidence',
            'created_at',
        )
        read_only_fields = ('id', 'source_name', 'created_at')


class ReconciliationEvidenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReconciliationEvidence
        fields = (
            'id',
            'reconciliation',
            'allocation',
            'requirement_evidence',
            'document',
            'evidence_role',
            'created_at',
        )
        read_only_fields = fields


class ReconciliationSerializer(serializers.ModelSerializer):
    rule_code = serializers.CharField(source='rule.rule_code', read_only=True)
    coverage_status = serializers.CharField(
        source='coverage.coverage_status', read_only=True, default=None
    )
    evidences = ReconciliationEvidenceSerializer(many=True, read_only=True)

    class Meta:
        model = Reconciliation
        fields = (
            'id',
            'requirement',
            'invoice_item',
            'rule',
            'rule_code',
            'period_start',
            'period_end',
            'unit_code',
            'observed_quantity',
            'billed_quantity',
            'status',
            'evidence_refs',
            'evaluated_at',
            'supersedes',
            'coverage',
            'coverage_status',
            'rule_engine_version',
            'expected_amount',
            'billed_amount',
            'evidences',
            'created_at',
        )
        read_only_fields = (
            'id',
            'rule_code',
            'observed_quantity',
            'billed_quantity',
            'status',
            'evidence_refs',
            'evaluated_at',
            'coverage_status',
            'rule_engine_version',
            'expected_amount',
            'billed_amount',
            'evidences',
            'created_at',
        )


class AlertActionSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source='actor.user.email', read_only=True)

    class Meta:
        model = AlertAction
        fields = (
            'id',
            'alert',
            'actor',
            'actor_email',
            'action_type',
            'reason',
            'evidence',
            'occurred_at',
            'created_at',
        )
        read_only_fields = ('id', 'actor', 'actor_email', 'occurred_at', 'created_at')


class CareAlertSerializer(serializers.ModelSerializer):
    rule_code = serializers.CharField(source='rule.rule_code', read_only=True)
    assigned_to_email = serializers.EmailField(
        source='assigned_to.user.email', read_only=True, default=None
    )
    actions = AlertActionSerializer(many=True, read_only=True)

    class Meta:
        model = CareAlert
        fields = (
            'id',
            'requirement',
            'reconciliation',
            'rule',
            'rule_code',
            'fingerprint',
            'severity',
            'reason',
            'assigned_to',
            'assigned_to_email',
            'due_at',
            'status',
            'actions',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'rule_code',
            'assigned_to_email',
            'status',
            'actions',
            'created_at',
            'updated_at',
        )


class CareAlertActionInputSerializer(serializers.Serializer):
    action_type = serializers.ChoiceField(choices=AlertAction.ActionType.choices)
    reason = serializers.CharField(min_length=3)
    assigned_to = serializers.UUIDField(required=False, allow_null=True)
    evidence = serializers.UUIDField(required=False, allow_null=True)


class ReconciliationResponseSerializer(serializers.Serializer):
    reconciliation = ReconciliationSerializer()
    alert = CareAlertSerializer(allow_null=True)


class CareAlertActionResponseSerializer(serializers.Serializer):
    alert = CareAlertSerializer()
    action = AlertActionSerializer()


class MetricSnapshotSerializer(serializers.ModelSerializer):
    ratio = serializers.SerializerMethodField()
    suppressed = serializers.SerializerMethodField()

    class Meta:
        model = MetricSnapshot
        fields = (
            'id',
            'metric_key',
            'metric_version',
            'period_start',
            'period_end',
            'dimensions',
            'numerator',
            'denominator',
            'unknown_count',
            'ratio',
            'suppressed',
            'computed_at',
            'created_at',
        )
        read_only_fields = ('id', 'ratio', 'suppressed', 'created_at')

    def get_suppressed(self, obj: MetricSnapshot) -> bool:
        return obj.denominator is not None and Decimal(0) < obj.denominator < SMALL_CELL_THRESHOLD

    def get_ratio(self, obj: MetricSnapshot) -> str | None:
        # DB-30: denominador cero = no calculable; grupo pequeño = suprimido
        if obj.numerator is None or obj.denominator is None or obj.denominator <= 0:
            return None
        if obj.denominator < SMALL_CELL_THRESHOLD:
            return None
        return str((obj.numerator / obj.denominator).quantize(Decimal('0.0001')))
