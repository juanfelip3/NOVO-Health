from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    ClinicalAmendment,
    ClinicalHistory,
    ClinicalNote,
    ClinicalTemplate,
    Diagnosis,
    Encounter,
    EncounterSnapshot,
    MedicalRecord,
    Observation,
)


class MedicalRecordSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)

    class Meta:
        model = MedicalRecord
        fields = (
            'id',
            'patient',
            'patient_name',
            'record_number',
            'opened_at',
            'last_attention_at',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'patient_name', 'last_attention_at', 'created_at', 'updated_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        patient = attrs.get('patient')
        if patient is not None and patient.tenant_id != tenant.id:
            raise serializers.ValidationError({'patient': 'Paciente no válido en este tenant.'})
        return attrs


class ClinicalTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ClinicalTemplate
        fields = (
            'id',
            'specialty_code',
            'name',
            'version',
            'schema',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'status', 'created_at', 'updated_at')

    def validate(self, attrs):
        if self.instance is not None and self.instance.status != ClinicalTemplate.Status.DRAFT:
            raise serializers.ValidationError(
                {'status': 'Una plantilla aprobada o retirada es inmutable; cree una nueva versión.'}
            )
        return attrs


class EncounterSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source='patient.full_name', read_only=True)
    record_number = serializers.CharField(source='record.record_number', read_only=True)
    practitioner_name = serializers.CharField(source='practitioner.display_name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True)
    branch_name = serializers.CharField(source='service.branch.name', read_only=True)
    closed_by_email = serializers.EmailField(
        source='closed_by.user.email', read_only=True, default=None
    )

    class Meta:
        model = Encounter
        fields = (
            'id',
            'record',
            'record_number',
            'admission',
            'patient',
            'patient_name',
            'practitioner',
            'practitioner_name',
            'service',
            'service_name',
            'branch_name',
            'started_at',
            'ended_at',
            'status',
            'version',
            'closed_by',
            'closed_by_email',
            'closed_at',
            'clinical_context',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'record_number',
            'patient_name',
            'practitioner_name',
            'service_name',
            'branch_name',
            'status',
            'version',
            'closed_by',
            'closed_by_email',
            'closed_at',
            'created_at',
            'updated_at',
        )
        extra_kwargs = {
            'record': {'required': False},
        }

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        if self.instance is not None and self.instance.is_locked:
            raise serializers.ValidationError(
                {'status': 'Una atención cerrada o cancelada no puede modificarse (DB-07).'}
            )

        patient = attrs.get('patient', getattr(self.instance, 'patient', None))
        record = attrs.get('record', getattr(self.instance, 'record', None))
        admission = attrs.get('admission', getattr(self.instance, 'admission', None))
        practitioner = attrs.get('practitioner', getattr(self.instance, 'practitioner', None))
        service = attrs.get('service', getattr(self.instance, 'service', None))

        for field_name, obj in (
            ('patient', patient),
            ('record', record),
            ('admission', admission),
            ('practitioner', practitioner),
            ('service', service),
        ):
            if obj is not None and obj.tenant_id != tenant.id:
                raise serializers.ValidationError(
                    {field_name: 'Referencia no válida en esta institución.'}
                )

        if record is not None and patient is not None and record.patient_id != patient.id:
            raise serializers.ValidationError(
                {'record': 'El expediente corresponde a otro paciente (DB-06).'}
            )
        if admission is not None and patient is not None and admission.patient_id != patient.id:
            raise serializers.ValidationError(
                {'admission': 'La admisión corresponde a otro paciente (DB-06).'}
            )
        if admission is not None and service is not None and admission.branch_id != service.branch_id:
            raise serializers.ValidationError(
                {'service': 'El servicio debe pertenecer a la misma sede de la admisión (DB-06).'}
            )
        return attrs


class CloseEncounterSerializer(serializers.Serializer):
    expected_version = serializers.IntegerField(min_value=1, required=False)
    ended_at = serializers.DateTimeField(required=False, allow_null=True)


class EncounterSnapshotSerializer(serializers.ModelSerializer):
    document_sha256 = serializers.CharField(source='document.sha256', read_only=True)
    document_filename = serializers.CharField(source='document.original_filename', read_only=True)
    finalized_by_email = serializers.EmailField(source='finalized_by.user.email', read_only=True)

    class Meta:
        model = EncounterSnapshot
        fields = (
            'id',
            'encounter',
            'version',
            'document',
            'document_filename',
            'document_sha256',
            'finalized_by',
            'finalized_by_email',
            'finalized_at',
            'schema_version',
            'previous',
            'created_at',
        )
        read_only_fields = fields


class CloseEncounterResponseSerializer(serializers.Serializer):
    encounter = EncounterSerializer()
    snapshot = EncounterSnapshotSerializer()


class ClinicalNoteSerializer(serializers.ModelSerializer):
    template_name = serializers.CharField(source='template.name', read_only=True)
    template_version = serializers.IntegerField(source='template.version', read_only=True)
    author_name = serializers.CharField(source='author.display_name', read_only=True)

    class Meta:
        model = ClinicalNote
        fields = (
            'id',
            'encounter',
            'template',
            'template_name',
            'template_version',
            'author',
            'author_name',
            'note_type',
            'content',
            'version',
            'finalized_at',
            'sha256',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'template_name',
            'template_version',
            'author_name',
            'finalized_at',
            'sha256',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        if self.instance is not None and self.instance.finalized_at is not None:
            raise serializers.ValidationError(
                {'detail': 'Una nota clínica definitiva es inmutable; agregue una adenda (DB-07).'}
            )
        encounter = attrs.get('encounter', getattr(self.instance, 'encounter', None))
        template = attrs.get('template', getattr(self.instance, 'template', None))
        author = attrs.get('author', getattr(self.instance, 'author', None))

        for field_name, obj in (('encounter', encounter), ('template', template), ('author', author)):
            if obj is not None and obj.tenant_id != tenant.id:
                raise serializers.ValidationError(
                    {field_name: 'Referencia no válida en esta institución.'}
                )
        if encounter is not None and encounter.is_locked:
            raise serializers.ValidationError(
                {'encounter': 'No pueden editarse ni agregarse notas en una atención cerrada (DB-07).'}
            )
        return attrs


class ClinicalAmendmentSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source='author.display_name', read_only=True)
    encounter_id = serializers.UUIDField(source='note.encounter_id', read_only=True)

    class Meta:
        model = ClinicalAmendment
        fields = (
            'id',
            'note',
            'encounter_id',
            'author',
            'author_name',
            'reason',
            'content',
            'recorded_at',
            'snapshot',
            'created_at',
        )
        read_only_fields = ('id', 'encounter_id', 'author_name', 'recorded_at', 'created_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        note = attrs.get('note')
        author = attrs.get('author')
        snapshot = attrs.get('snapshot')
        for field_name, obj in (('note', note), ('author', author), ('snapshot', snapshot)):
            if obj is not None and obj.tenant_id != tenant.id:
                raise serializers.ValidationError(
                    {field_name: 'Referencia no válida en esta institución.'}
                )
        if not (attrs.get('reason') or '').strip():
            raise serializers.ValidationError({'reason': 'El motivo de la adenda es obligatorio.'})
        if not isinstance(attrs.get('content'), dict) or not attrs.get('content'):
            raise serializers.ValidationError(
                {'content': 'La adenda debe incluir contenido estructurado.'}
            )
        return attrs


class CreateAmendmentResponseSerializer(serializers.Serializer):
    amendment = ClinicalAmendmentSerializer()
    snapshot = EncounterSnapshotSerializer()


class ClinicalHistorySerializer(serializers.ModelSerializer):
    recorded_by_name = serializers.CharField(source='recorded_by.display_name', read_only=True)
    code_value = serializers.CharField(source='code.code', read_only=True, default=None)
    code_label = serializers.CharField(source='code.label', read_only=True, default=None)

    class Meta:
        model = ClinicalHistory
        fields = (
            'id',
            'record',
            'encounter',
            'category',
            'code',
            'code_value',
            'code_label',
            'description',
            'status',
            'recorded_by',
            'recorded_by_name',
            'previous',
            'created_at',
        )
        read_only_fields = ('id', 'code_value', 'code_label', 'recorded_by_name', 'created_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = ClinicalHistory(
            tenant=tenant,
            record=attrs.get('record'),
            encounter=attrs.get('encounter'),
            category=attrs.get('category'),
            code=attrs.get('code'),
            description=attrs.get('description', ''),
            status=attrs.get('status', ClinicalHistory.Status.ACTIVE),
            recorded_by=attrs.get('recorded_by'),
            previous=attrs.get('previous'),
        )
        try:
            candidate.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class ObservationSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source='author.display_name', read_only=True)

    class Meta:
        model = Observation
        fields = (
            'id',
            'encounter',
            'code',
            'local_code',
            'value_numeric',
            'value_text',
            'unit_code',
            'observed_at',
            'author',
            'author_name',
            'created_at',
        )
        read_only_fields = ('id', 'author_name', 'created_at')

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        candidate = Observation(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            encounter=attrs.get('encounter', getattr(self.instance, 'encounter', None)),
            code=attrs.get('code', getattr(self.instance, 'code', None)),
            local_code=attrs.get('local_code', getattr(self.instance, 'local_code', '')),
            value_numeric=attrs.get('value_numeric', getattr(self.instance, 'value_numeric', None)),
            value_text=attrs.get('value_text', getattr(self.instance, 'value_text', None)),
            unit_code=attrs.get('unit_code', getattr(self.instance, 'unit_code', None)),
            author=attrs.get('author', getattr(self.instance, 'author', None)),
        )
        try:
            candidate.clean()
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                raise serializers.ValidationError({'encounter': str(exc)}) from exc
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs


class DiagnosisSerializer(serializers.ModelSerializer):
    code_value = serializers.CharField(source='code.code', read_only=True)
    code_label = serializers.CharField(source='code.label', read_only=True)
    catalog_key = serializers.CharField(source='code.release.catalog_key', read_only=True)
    catalog_version = serializers.CharField(source='code.release.version', read_only=True)
    author_name = serializers.CharField(source='author.display_name', read_only=True)

    class Meta:
        model = Diagnosis
        fields = (
            'id',
            'encounter',
            'code',
            'code_value',
            'code_label',
            'catalog_key',
            'catalog_version',
            'diagnosis_role',
            'diagnosis_type',
            'author',
            'author_name',
            'recorded_at',
            'created_at',
        )
        read_only_fields = (
            'id',
            'code_value',
            'code_label',
            'catalog_key',
            'catalog_version',
            'author_name',
            'created_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        encounter = attrs.get('encounter', getattr(self.instance, 'encounter', None))
        diagnosis_role = attrs.get(
            'diagnosis_role',
            getattr(self.instance, 'diagnosis_role', Diagnosis.Role.PRIMARY),
        )
        candidate = Diagnosis(
            id=self.instance.id if self.instance else None,
            tenant=tenant,
            encounter=encounter,
            code=attrs.get('code', getattr(self.instance, 'code', None)),
            diagnosis_role=diagnosis_role,
            diagnosis_type=attrs.get('diagnosis_type', getattr(self.instance, 'diagnosis_type', None)),
            author=attrs.get('author', getattr(self.instance, 'author', None)),
        )
        try:
            candidate.clean()
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                raise serializers.ValidationError({'encounter': str(exc)}) from exc
            raise serializers.ValidationError(exc.message_dict) from exc

        if encounter is not None and diagnosis_role == Diagnosis.Role.PRIMARY:
            existing_primary = Diagnosis.objects.filter(
                tenant=tenant,
                encounter=encounter,
                diagnosis_role=Diagnosis.Role.PRIMARY,
            )
            if self.instance is not None:
                existing_primary = existing_primary.exclude(pk=self.instance.pk)
            if existing_primary.exists():
                raise serializers.ValidationError(
                    {'diagnosis_role': 'La atención ya tiene un diagnóstico principal.'}
                )
        return attrs
