from django.core.exceptions import PermissionDenied
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer
from audit.models import AuditEvent
from audit.services import record_audit_event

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
from .serializers import (
    ClinicalAmendmentSerializer,
    ClinicalHistorySerializer,
    ClinicalNoteSerializer,
    ClinicalTemplateSerializer,
    CloseEncounterResponseSerializer,
    CloseEncounterSerializer,
    CreateAmendmentResponseSerializer,
    DiagnosisSerializer,
    EncounterSerializer,
    EncounterSnapshotSerializer,
    MedicalRecordSerializer,
    ObservationSerializer,
)
from .services import (
    ClinicalConflictError,
    ClinicalRuleError,
    close_encounter,
    create_clinical_amendment,
    open_encounter,
)


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar expedientes clínicos longitudinales'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar detalle de expediente clínico'),
    create=extend_schema(tags=['Clinical'], summary='Abrir expediente clínico institucional'),
)
class MedicalRecordViewSet(viewsets.ModelViewSet):
    serializer_class = MedicalRecordSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('patient', 'record_number')
    required_permissions_by_action = {
        'list': ('patients.record.view',),
        'retrieve': ('patients.record.view',),
        'create': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return MedicalRecord.objects.none()
        return MedicalRecord.objects.select_related('patient').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        record = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='medical_record.create',
            target_type='medical_record',
            target_id=record.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'patient_id': str(record.patient_id)},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar plantillas clínicas versionadas'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar plantilla clínica'),
    create=extend_schema(tags=['Clinical'], summary='Crear borrador de plantilla clínica'),
    partial_update=extend_schema(tags=['Clinical'], summary='Editar plantilla clínica en borrador'),
)
class ClinicalTemplateViewSet(viewsets.ModelViewSet):
    serializer_class = ClinicalTemplateSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('specialty_code', 'status')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
        'create': ('clinical.encounter.manage',),
        'partial_update': ('clinical.encounter.manage',),
        'approve': ('clinical.encounter.manage',),
        'retire': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ClinicalTemplate.objects.none()
        return ClinicalTemplate.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        template = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='clinical_template.create',
            target_type='clinical_template',
            target_id=template.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'name': template.name, 'version': template.version},
            request=self.request,
        )

    @extend_schema(
        tags=['Clinical'],
        summary='Aprobar plantilla clínica (vuelve su esquema inmutable)',
        request=None,
        responses={200: ClinicalTemplateSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='approve')
    def approve(self, request, pk=None):
        template = self.get_object()
        if template.status != ClinicalTemplate.Status.DRAFT:
            return Response(
                {'detail': 'Solo pueden aprobarse plantillas en estado draft.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        template.status = ClinicalTemplate.Status.APPROVED
        template.save()
        return Response(self.get_serializer(template).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['Clinical'],
        summary='Retirar plantilla clínica aprobada',
        request=None,
        responses={200: ClinicalTemplateSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='retire')
    def retire(self, request, pk=None):
        template = self.get_object()
        if template.status != ClinicalTemplate.Status.APPROVED:
            return Response(
                {'detail': 'Solo pueden retirarse plantillas en estado approved.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        template.status = ClinicalTemplate.Status.RETIRED
        template.save()
        return Response(self.get_serializer(template).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar eventos de atención clínica'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar detalle de una atención clínica'),
    create=extend_schema(
        tags=['Clinical'],
        summary='Abrir evento de atención clínica (crea expediente si no existe)',
        responses={201: EncounterSerializer, 400: DetailResponseSerializer},
    ),
    partial_update=extend_schema(
        tags=['Clinical'],
        summary='Actualizar contexto o fin asistencial de una atención abierta',
    ),
)
class EncounterViewSet(viewsets.ModelViewSet):
    serializer_class = EncounterSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('patient', 'record', 'admission', 'practitioner', 'service', 'status')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
        'create': ('clinical.encounter.manage',),
        'partial_update': ('clinical.encounter.manage',),
        'close': ('clinical.encounter.manage',),
        'cancel': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Encounter.objects.none()
        return Encounter.objects.select_related(
            'patient', 'record', 'practitioner', 'service__branch', 'closed_by__user'
        ).filter(tenant=self.request.tenant_context.tenant)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            encounter = open_encounter(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                patient=data['patient'],
                practitioner=data['practitioner'],
                service=data['service'],
                admission=data.get('admission'),
                record=data.get('record'),
                started_at=data.get('started_at'),
                clinical_context=data.get('clinical_context'),
                request=request,
            )
        except ClinicalRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(encounter).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        encounter = serializer.save(version=serializer.instance.version + 1)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='encounter.update',
            target_type='encounter',
            target_id=encounter.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'version': encounter.version},
            request=self.request,
        )

    @extend_schema(
        tags=['Clinical'],
        summary='Cerrar atención atómicamente y generar snapshot inmutable con SHA-256 (DB-07)',
        request=CloseEncounterSerializer,
        responses={
            200: CloseEncounterResponseSerializer,
            400: DetailResponseSerializer,
            409: DetailResponseSerializer,
        },
    )
    @action(detail=True, methods=['post'], url_path='close')
    def close(self, request, pk=None):
        encounter = self.get_object()
        serializer = CloseEncounterSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            closed, snapshot = close_encounter(
                encounter=encounter,
                actor_membership=request.tenant_context.membership,
                expected_version=serializer.validated_data.get('expected_version'),
                ended_at=serializer.validated_data.get('ended_at'),
                request=request,
            )
        except ClinicalConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except ClinicalRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'encounter': EncounterSerializer(closed, context={'request': request}).data,
                'snapshot': EncounterSnapshotSerializer(snapshot, context={'request': request}).data,
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=['Clinical'],
        summary='Cancelar una atención abierta',
        request=None,
        responses={200: EncounterSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        encounter = self.get_object()
        if encounter.is_locked:
            return Response(
                {'detail': 'Una atención cerrada o cancelada no puede cancelarse.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        encounter.status = Encounter.Status.CANCELLED
        encounter.version = encounter.version + 1
        encounter.save()
        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='encounter.cancel',
            target_type='encounter',
            target_id=encounter.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            request=request,
        )
        return Response(self.get_serializer(encounter).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar snapshots inmutables de atenciones'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar detalle de un snapshot clínico'),
)
class EncounterSnapshotViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = EncounterSnapshotSerializer
    permission_classes = [HasTenantPermission]
    filterset_fields = ('encounter',)
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return EncounterSnapshot.objects.none()
        return EncounterSnapshot.objects.select_related('document', 'finalized_by__user').filter(
            tenant=self.request.tenant_context.tenant
        )


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar notas clínicas'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar nota clínica'),
    create=extend_schema(tags=['Clinical'], summary='Registrar nota clínica en borrador'),
    partial_update=extend_schema(
        tags=['Clinical'],
        summary='Editar nota clínica en borrador (bloqueada tras cierre)',
    ),
)
class ClinicalNoteViewSet(viewsets.ModelViewSet):
    serializer_class = ClinicalNoteSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('encounter', 'note_type', 'author')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
        'create': ('clinical.encounter.manage',),
        'partial_update': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ClinicalNote.objects.none()
        return ClinicalNote.objects.select_related('template', 'author', 'encounter').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        note = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='clinical_note.create',
            target_type='clinical_note',
            target_id=note.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'encounter_id': str(note.encounter_id), 'note_type': note.note_type},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar adendas clínicas'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar adenda clínica'),
    create=extend_schema(
        tags=['Clinical'],
        summary='Agregar adenda a nota definitiva y generar nuevo snapshot encadenado (DB-08)',
        responses={201: CreateAmendmentResponseSerializer, 400: DetailResponseSerializer},
    ),
)
class ClinicalAmendmentViewSet(viewsets.ModelViewSet):
    serializer_class = ClinicalAmendmentSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('note', 'note__encounter', 'author')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
        'create': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ClinicalAmendment.objects.none()
        qs = ClinicalAmendment.objects.select_related('note', 'author', 'snapshot').filter(
            tenant=self.request.tenant_context.tenant
        )
        encounter_id = self.request.query_params.get('encounter')
        if encounter_id:
            qs = qs.filter(note__encounter_id=encounter_id)
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            amendment, new_snapshot = create_clinical_amendment(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                note=data['note'],
                author=data['author'],
                reason=data['reason'],
                content=data['content'],
                snapshot=data.get('snapshot'),
                request=request,
            )
        except ClinicalRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'amendment': ClinicalAmendmentSerializer(amendment, context={'request': request}).data,
                'snapshot': EncounterSnapshotSerializer(
                    new_snapshot, context={'request': request}
                ).data,
            },
            status=status.HTTP_201_CREATED,
        )


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar antecedentes y alergias estructuradas'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar antecedente o alergia'),
    create=extend_schema(tags=['Clinical'], summary='Registrar antecedente o nueva versión histórica'),
)
class ClinicalHistoryViewSet(viewsets.ModelViewSet):
    serializer_class = ClinicalHistorySerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('record', 'encounter', 'category', 'status')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
        'create': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ClinicalHistory.objects.none()
        return ClinicalHistory.objects.select_related('recorded_by', 'code').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        entry = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='clinical_history.create',
            target_type='clinical_history',
            target_id=entry.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'record_id': str(entry.record_id), 'category': entry.category},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar signos vitales y observaciones'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar observación clínica'),
    create=extend_schema(tags=['Clinical'], summary='Registrar signo vital u observación'),
    partial_update=extend_schema(tags=['Clinical'], summary='Editar observación en atención abierta'),
    destroy=extend_schema(tags=['Clinical'], summary='Eliminar observación en atención abierta'),
)
class ObservationViewSet(viewsets.ModelViewSet):
    serializer_class = ObservationSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']
    filterset_fields = ('encounter', 'local_code')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
        'create': ('clinical.encounter.manage',),
        'partial_update': ('clinical.encounter.manage',),
        'destroy': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Observation.objects.none()
        return Observation.objects.select_related('author', 'encounter').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            instance.delete()
        except PermissionDenied as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    list=extend_schema(tags=['Clinical'], summary='Listar diagnósticos CIE-10 registrados'),
    retrieve=extend_schema(tags=['Clinical'], summary='Consultar diagnóstico'),
    create=extend_schema(tags=['Clinical'], summary='Registrar diagnóstico validado contra CIE-10 (DB-29)'),
    partial_update=extend_schema(tags=['Clinical'], summary='Editar diagnóstico en atención abierta'),
    destroy=extend_schema(tags=['Clinical'], summary='Eliminar diagnóstico en atención abierta'),
)
class DiagnosisViewSet(viewsets.ModelViewSet):
    serializer_class = DiagnosisSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']
    filterset_fields = ('encounter', 'diagnosis_role')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view',),
        'retrieve': ('clinical.encounter.view',),
        'create': ('clinical.encounter.manage',),
        'partial_update': ('clinical.encounter.manage',),
        'destroy': ('clinical.encounter.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Diagnosis.objects.none()
        return Diagnosis.objects.select_related('code__release', 'author', 'encounter').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        dx = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='diagnosis.create',
            target_type='diagnosis',
            target_id=dx.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'encounter_id': str(dx.encounter_id), 'code': dx.code.code},
            request=self.request,
        )

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            instance.delete()
        except PermissionDenied as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)
