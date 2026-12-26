from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    Affiliation,
    Patient,
    PatientAuthorization,
    PatientIdentifier,
    PatientIdentityCase,
    Payer,
)


class PayerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payer
        fields = ('id', 'name', 'payer_code', 'tax_id', 'active', 'created_at', 'updated_at')
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate_payer_code(self, value: str) -> str:
        cleaned = value.strip().upper()
        tenant = self.context['request'].tenant_context.tenant
        qs = Payer.objects.filter(tenant=tenant, payer_code=cleaned)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('Ya existe un pagador con ese código en la institución.')
        return cleaned


class PatientIdentifierSerializer(serializers.ModelSerializer):
    class Meta:
        model = PatientIdentifier
        fields = (
            'id',
            'patient',
            'id_type',
            'id_value',
            'issuer',
            'valid_from',
            'valid_to',
            'verification_status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        patient = attrs.get('patient') or getattr(self.instance, 'patient', None)
        if patient is not None and patient.tenant_id != tenant.id:
            raise serializers.ValidationError({'patient': 'El paciente no pertenece a esta institución.'})

        candidate = PatientIdentifier(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            patient=patient,
            id_type=attrs.get('id_type', getattr(self.instance, 'id_type', '')),
            id_value=attrs.get('id_value', getattr(self.instance, 'id_value', '')),
            issuer=attrs.get('issuer', getattr(self.instance, 'issuer', 'CO')),
            valid_from=attrs.get('valid_from', getattr(self.instance, 'valid_from', None)),
            valid_to=attrs.get('valid_to', getattr(self.instance, 'valid_to', None)),
            verification_status=attrs.get(
                'verification_status',
                getattr(
                    self.instance,
                    'verification_status',
                    PatientIdentifier.VerificationStatus.UNVERIFIED,
                ),
            ),
        )
        try:
            candidate.full_clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class AffiliationSerializer(serializers.ModelSerializer):
    payer_name = serializers.CharField(source='payer.name', read_only=True, default=None)

    class Meta:
        model = Affiliation
        fields = (
            'id',
            'patient',
            'payer',
            'payer_name',
            'regime_code',
            'user_type_code',
            'valid_from',
            'valid_to',
            'source',
            'verification_status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'payer_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        patient = attrs.get('patient') or getattr(self.instance, 'patient', None)
        payer = attrs.get('payer', getattr(self.instance, 'payer', None))
        if patient is not None and patient.tenant_id != tenant.id:
            raise serializers.ValidationError({'patient': 'El paciente no pertenece a esta institución.'})
        if payer is not None and payer.tenant_id != tenant.id:
            raise serializers.ValidationError({'payer': 'El pagador no pertenece a esta institución.'})
        valid_from = attrs.get('valid_from', getattr(self.instance, 'valid_from', None))
        valid_to = attrs.get('valid_to', getattr(self.instance, 'valid_to', None))
        if valid_from and valid_to and valid_to < valid_from:
            raise serializers.ValidationError({'valid_to': 'La fecha fin no puede ser anterior al inicio.'})
        return attrs


class PatientAuthorizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PatientAuthorization
        fields = (
            'id',
            'patient',
            'representative_ref',
            'purpose',
            'legal_basis',
            'document',
            'valid_from',
            'valid_to',
            'revoked_at',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'revoked_at', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        patient = attrs.get('patient') or getattr(self.instance, 'patient', None)
        document = attrs.get('document', getattr(self.instance, 'document', None))
        if patient is not None and patient.tenant_id != tenant.id:
            raise serializers.ValidationError({'patient': 'El paciente no pertenece a esta institución.'})
        if document is not None and document.tenant_id != tenant.id:
            raise serializers.ValidationError({'document': 'El documento no pertenece a esta institución.'})
        return attrs


class PatientSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    identifiers = PatientIdentifierSerializer(many=True, read_only=True)
    id_type = serializers.CharField(max_length=15, write_only=True, required=False, allow_blank=True)
    id_value = serializers.CharField(max_length=60, write_only=True, required=False, allow_blank=True)
    issuer = serializers.CharField(max_length=80, write_only=True, required=False, default='CO')

    class Meta:
        model = Patient
        fields = (
            'id',
            'given_names',
            'family_names',
            'full_name',
            'birth_date',
            'sex_code',
            'municipality_code',
            'address',
            'phone',
            'email',
            'status',
            'identifiers',
            'id_type',
            'id_value',
            'issuer',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'full_name', 'identifiers', 'created_at', 'updated_at')


class PatientDuplicateResponseSerializer(serializers.Serializer):
    detail = serializers.CharField()
    identity_case_id = serializers.UUIDField()
    candidate_patient_id = serializers.UUIDField()


class PatientIdentityCaseSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    candidate_name = serializers.CharField(source='candidate.full_name', read_only=True)
    reviewed_by_email = serializers.EmailField(
        source='reviewed_by.user.email', read_only=True, default=None
    )

    class Meta:
        model = PatientIdentityCase
        fields = (
            'id',
            'patient',
            'patient_name',
            'candidate',
            'candidate_name',
            'status',
            'reviewed_by',
            'reviewed_by_email',
            'decision_reason',
            'reviewed_at',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'patient_name',
            'candidate_name',
            'reviewed_by',
            'reviewed_by_email',
            'reviewed_at',
            'created_at',
            'updated_at',
        )


class ResolveIdentityCaseSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[
            PatientIdentityCase.Status.DISTINCT,
            PatientIdentityCase.Status.LINKED,
            PatientIdentityCase.Status.REJECTED,
        ]
    )
    decision_reason = serializers.CharField(min_length=5)


class PatientSummaryResponseSerializer(serializers.Serializer):
    patient = PatientSerializer()
    affiliations = AffiliationSerializer(many=True)
    authorizations = PatientAuthorizationSerializer(many=True)
