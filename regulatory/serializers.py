from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    IntegrationAttempt,
    IntegrationConfig,
    IntegrationOperation,
    RdaDocument,
    RdaSubmission,
    RegulatoryRelease,
    RipsDocument,
    RipsSubmission,
    ValidationResult,
    ValidationRule,
    ValidationRun,
)


class ValidationRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ValidationRule
        fields = ('id', 'release', 'rule_code', 'origin', 'severity', 'description', 'config', 'created_at')
        read_only_fields = ('id', 'created_at')


class RegulatoryReleaseSerializer(serializers.ModelSerializer):
    rules_count = serializers.IntegerField(source='rules.count', read_only=True)

    class Meta:
        model = RegulatoryRelease
        fields = (
            'id',
            'standard',
            'version',
            'norm_ref',
            'effective_from',
            'effective_to',
            'manifest',
            'status',
            'rules_count',
            'created_at',
        )
        read_only_fields = ('id', 'status', 'rules_count', 'created_at')


class IntegrationConfigSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source='source.name', read_only=True)

    class Meta:
        model = IntegrationConfig
        fields = (
            'id',
            'source',
            'source_name',
            'environment',
            'adapter_key',
            'endpoint_ref',
            'secret_ref',
            'enabled',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'source_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = IntegrationConfig(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            source=attrs.get('source', getattr(self.instance, 'source', None)),
            environment=attrs.get(
                'environment', getattr(self.instance, 'environment', IntegrationConfig.Environment.SANDBOX)
            ),
            adapter_key=attrs.get('adapter_key', getattr(self.instance, 'adapter_key', '')),
            endpoint_ref=attrs.get('endpoint_ref', getattr(self.instance, 'endpoint_ref', '')),
            secret_ref=attrs.get('secret_ref', getattr(self.instance, 'secret_ref', '')),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class IntegrationAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = IntegrationAttempt
        fields = (
            'id',
            'operation',
            'attempt_number',
            'started_at',
            'finished_at',
            'outcome',
            'response_document',
            'error_code',
            'created_at',
        )
        read_only_fields = ('id', 'created_at')


class IntegrationOperationSerializer(serializers.ModelSerializer):
    adapter_key = serializers.CharField(source='config.adapter_key', read_only=True)
    attempts = IntegrationAttemptSerializer(many=True, read_only=True)

    class Meta:
        model = IntegrationOperation
        fields = (
            'id',
            'config',
            'adapter_key',
            'operation_type',
            'idempotency_key',
            'correlation_id',
            'request_document',
            'response_document',
            'status',
            'attempt_count',
            'next_attempt_at',
            'last_error_code',
            'attempts',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'adapter_key',
            'correlation_id',
            'status',
            'attempt_count',
            'next_attempt_at',
            'last_error_code',
            'attempts',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        config = attrs.get('config')
        if config is not None and config.tenant_id != tenant.id:
            raise serializers.ValidationError({'config': 'La configuración no pertenece al tenant.'})
        return attrs


class RipsDocumentSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source='invoice.invoice_number', read_only=True, default=None)
    release_version = serializers.CharField(source='release.version', read_only=True)
    json_sha256 = serializers.CharField(source='json_document.sha256', read_only=True)

    class Meta:
        model = RipsDocument
        fields = (
            'id',
            'invoice',
            'invoice_number',
            'adjustment',
            'release',
            'release_version',
            'json_document',
            'json_sha256',
            'fev_document',
            'previous',
            'transaction_kind',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'invoice_number',
            'release_version',
            'json_document',
            'json_sha256',
            'fev_document',
            'status',
            'created_at',
            'updated_at',
        )


class RipsSubmissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RipsSubmission
        fields = (
            'id',
            'rips',
            'operation',
            'response_document',
            'cuv',
            'status',
            'submitted_at',
            'responded_at',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = RipsSubmission(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            rips=attrs.get('rips', getattr(self.instance, 'rips', None)),
            operation=attrs.get('operation', getattr(self.instance, 'operation', None)),
            response_document=attrs.get(
                'response_document', getattr(self.instance, 'response_document', None)
            ),
            cuv=attrs.get('cuv', getattr(self.instance, 'cuv', None)),
            status=attrs.get('status', getattr(self.instance, 'status', RipsSubmission.Status.PENDING)),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class RdaDocumentSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    release_version = serializers.CharField(source='release.version', read_only=True)
    payload_sha256 = serializers.CharField(source='payload_document.sha256', read_only=True)

    class Meta:
        model = RdaDocument
        fields = (
            'id',
            'patient',
            'patient_name',
            'encounter',
            'dispensation',
            'release',
            'release_version',
            'kind',
            'payload_document',
            'payload_sha256',
            'previous',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'patient_name',
            'release_version',
            'payload_document',
            'payload_sha256',
            'status',
            'created_at',
            'updated_at',
        )


class RdaSubmissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RdaSubmission
        fields = (
            'id',
            'rda',
            'operation',
            'response_document',
            'remote_id',
            'status',
            'submitted_at',
            'responded_at',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')


class ValidationResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = ValidationResult
        fields = (
            'id',
            'run',
            'rule',
            'rule_code',
            'severity',
            'path',
            'message',
            'evaluated_at',
            'created_at',
        )
        read_only_fields = fields


class ValidationRunSerializer(serializers.ModelSerializer):
    release_version = serializers.CharField(source='release.version', read_only=True)
    results = ValidationResultSerializer(many=True, read_only=True)

    class Meta:
        model = ValidationRun
        fields = (
            'id',
            'rips',
            'rda',
            'release',
            'release_version',
            'operation',
            'origin',
            'engine_version',
            'started_at',
            'finished_at',
            'status',
            'response_document',
            'results',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'release_version', 'results', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = ValidationRun(
            tenant=tenant,
            rips=attrs.get('rips'),
            rda=attrs.get('rda'),
            release=attrs.get('release'),
            operation=attrs.get('operation'),
            origin=attrs.get('origin', ValidationRun.Origin.LOCAL),
            status=attrs.get('status', ValidationRun.Status.RUNNING),
            response_document=attrs.get('response_document'),
        )
        try:
            candidate.clean()
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                raise serializers.ValidationError({'detail': str(exc)}) from exc
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs
