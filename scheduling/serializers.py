from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import Admission, Appointment, ScheduleBlock


class ScheduleBlockSerializer(serializers.ModelSerializer):
    practitioner_name = serializers.CharField(source='practitioner.display_name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True, default=None)

    class Meta:
        model = ScheduleBlock
        fields = (
            'id',
            'practitioner',
            'practitioner_name',
            'service',
            'service_name',
            'starts_at',
            'ends_at',
            'kind',
            'reason',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'practitioner_name', 'service_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        practitioner = attrs.get('practitioner') or getattr(self.instance, 'practitioner', None)
        service = attrs.get('service', getattr(self.instance, 'service', None))
        starts_at = attrs.get('starts_at') or getattr(self.instance, 'starts_at', None)
        ends_at = attrs.get('ends_at') or getattr(self.instance, 'ends_at', None)

        if practitioner is not None and practitioner.tenant_id != tenant.id:
            raise serializers.ValidationError({'practitioner': 'Profesional no válido en este tenant.'})
        if service is not None and service.tenant_id != tenant.id:
            raise serializers.ValidationError({'service': 'Servicio no válido en este tenant.'})
        if starts_at and ends_at and ends_at <= starts_at:
            raise serializers.ValidationError(
                {'ends_at': 'La hora de fin debe ser posterior a la de inicio.'}
            )
        return attrs


class AppointmentSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    practitioner_name = serializers.CharField(source='practitioner.display_name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True)
    branch_id = serializers.UUIDField(source='service.branch_id', read_only=True)
    branch_name = serializers.CharField(source='service.branch.name', read_only=True)

    class Meta:
        model = Appointment
        fields = (
            'id',
            'patient',
            'patient_name',
            'practitioner',
            'practitioner_name',
            'service',
            'service_name',
            'branch_id',
            'branch_name',
            'starts_at',
            'ends_at',
            'status',
            'reason',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'patient_name',
            'practitioner_name',
            'service_name',
            'branch_id',
            'branch_name',
            'status',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        for field_name in ('patient', 'practitioner', 'service'):
            obj = attrs.get(field_name)
            if obj is not None and obj.tenant_id != tenant.id:
                raise serializers.ValidationError(
                    {field_name: 'Referencia no válida en esta institución.'}
                )
        starts_at = attrs.get('starts_at')
        ends_at = attrs.get('ends_at')
        if starts_at and ends_at and ends_at <= starts_at:
            raise serializers.ValidationError(
                {'ends_at': 'La hora de fin debe ser posterior a la hora de inicio.'}
            )
        return attrs


class RescheduleAppointmentSerializer(serializers.Serializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    reason = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class CancelAppointmentSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class AdmissionSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    payer_name = serializers.CharField(source='payer.name', read_only=True, default=None)

    class Meta:
        model = Admission
        fields = (
            'id',
            'patient',
            'patient_name',
            'appointment',
            'branch',
            'branch_name',
            'payer',
            'payer_name',
            'admitted_at',
            'coverage_status',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'patient_name',
            'branch_name',
            'payer_name',
            'status',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Admission(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            patient=attrs.get('patient', getattr(self.instance, 'patient', None)),
            appointment=attrs.get('appointment', getattr(self.instance, 'appointment', None)),
            branch=attrs.get('branch', getattr(self.instance, 'branch', None)),
            payer=attrs.get('payer', getattr(self.instance, 'payer', None)),
            coverage_status=attrs.get(
                'coverage_status',
                getattr(self.instance, 'coverage_status', Admission.CoverageStatus.UNKNOWN),
            ),
            status=getattr(self.instance, 'status', Admission.Status.OPEN),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs
