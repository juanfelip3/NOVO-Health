from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import Practitioner, PractitionerService, Service


class PractitionerSerializer(serializers.ModelSerializer):
    membership_email = serializers.EmailField(
        source='membership.user.email', read_only=True, default=None
    )

    class Meta:
        model = Practitioner
        fields = (
            'id',
            'membership',
            'membership_email',
            'id_type',
            'id_number',
            'display_name',
            'registration_ref',
            'specialty_code',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'membership_email', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        membership = attrs.get('membership')
        if membership is not None and membership.tenant_id != tenant.id:
            raise serializers.ValidationError(
                {'membership': 'La membresía no pertenece a esta institución.'}
            )

        id_type = (attrs.get('id_type') or getattr(self.instance, 'id_type', '')).strip().upper()
        id_number = (
            (attrs.get('id_number') or getattr(self.instance, 'id_number', '')).strip().upper()
        )
        qs = Practitioner.objects.filter(tenant=tenant, id_type=id_type, id_number=id_number)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                {'id_number': 'Ya existe un profesional con ese documento en la institución.'}
            )
        return attrs


class ServiceSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source='branch.name', read_only=True)

    class Meta:
        model = Service
        fields = (
            'id',
            'branch',
            'branch_name',
            'name',
            'service_code',
            'reps_service_ref',
            'modality_code',
            'active',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'branch_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        branch = attrs.get('branch') or getattr(self.instance, 'branch', None)
        if branch is not None and branch.tenant_id != tenant.id:
            raise serializers.ValidationError({'branch': 'La sede no pertenece a esta institución.'})

        code = (
            (attrs.get('service_code') or getattr(self.instance, 'service_code', ''))
            .strip()
            .upper()
        )
        if branch is not None and code:
            qs = Service.objects.filter(tenant=tenant, branch=branch, service_code=code)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError(
                    {'service_code': 'Ya existe un servicio con ese código en esta sede.'}
                )
        return attrs


class PractitionerServiceSerializer(serializers.ModelSerializer):
    practitioner_name = serializers.CharField(source='practitioner.display_name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True)
    branch_name = serializers.CharField(source='service.branch.name', read_only=True)

    class Meta:
        model = PractitionerService
        fields = (
            'id',
            'practitioner',
            'practitioner_name',
            'service',
            'service_name',
            'branch_name',
            'valid_from',
            'valid_to',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'practitioner_name',
            'service_name',
            'branch_name',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        practitioner = attrs.get('practitioner') or getattr(self.instance, 'practitioner', None)
        service = attrs.get('service') or getattr(self.instance, 'service', None)
        valid_from = attrs.get('valid_from') or getattr(self.instance, 'valid_from', None)
        valid_to = attrs.get('valid_to', getattr(self.instance, 'valid_to', None))

        candidate = PractitionerService(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            practitioner=practitioner,
            service=service,
            valid_from=valid_from,
            valid_to=valid_to,
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc

        return attrs
