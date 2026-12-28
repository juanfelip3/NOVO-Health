from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.models import Membership
from accounts.serializers import DetailResponseSerializer
from documents.models import Document
from orders.views import HasAnyTenantPermission

from .models import (
    CareAlert,
    CareJourney,
    CareRequirement,
    CareRequirementEvidence,
    MetricSnapshot,
    Reconciliation,
    SourceCoverage,
    TraceEvent,
)
from .serializers import (
    CareAlertActionInputSerializer,
    CareAlertActionResponseSerializer,
    CareAlertSerializer,
    CareJourneySerializer,
    CareRequirementEvidenceSerializer,
    CareRequirementSerializer,
    MetricSnapshotSerializer,
    ReconciliationResponseSerializer,
    ReconciliationSerializer,
    SourceCoverageSerializer,
    TraceEventSerializer,
)
from .services import (
    TraceConflictError,
    TraceRuleError,
    act_on_care_alert,
    attach_requirement_evidence,
    evaluate_reconciliation,
    refresh_requirement_status,
)


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar declaraciones de cobertura por fuente (DB-21)'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar cobertura de fuente'),
    create=extend_schema(tags=['Trace'], summary='Declarar cobertura y frescura de fuente'),
)
class SourceCoverageViewSet(viewsets.ModelViewSet):
    serializer_class = SourceCoverageSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('source', 'data_kind', 'coverage_status')
    required_permissions_by_action = {
        'list': ('trace.view', 'integrity.view', 'analytics.view'),
        'retrieve': ('trace.view', 'integrity.view', 'analytics.view'),
        'create': ('trace.alert.manage', 'integrity.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return SourceCoverage.objects.none()
        return SourceCoverage.objects.select_related('source').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar recorridos asistenciales (CareJourney)'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar recorrido asistencial'),
    create=extend_schema(tags=['Trace'], summary='Abrir recorrido asistencial'),
    partial_update=extend_schema(tags=['Trace'], summary='Actualizar estado del recorrido'),
)
class CareJourneyViewSet(viewsets.ModelViewSet):
    serializer_class = CareJourneySerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('patient', 'status')
    required_permissions_by_action = {
        'list': ('trace.view', 'integrity.view'),
        'retrieve': ('trace.view', 'integrity.view'),
        'create': ('trace.alert.manage',),
        'partial_update': ('trace.alert.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return CareJourney.objects.none()
        return (
            CareJourney.objects.select_related('patient')
            .prefetch_related('requirements__order_item__code', 'requirements__evidences__verified_by__user')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar requisitos de atención (CareRequirement)'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar requisito de atención'),
    create=extend_schema(tags=['Trace'], summary='Registrar requisito de seguimiento por línea de orden'),
    partial_update=extend_schema(tags=['Trace'], summary='Actualizar cobertura y recalcular estado (DB-21)'),
)
class CareRequirementViewSet(viewsets.ModelViewSet):
    serializer_class = CareRequirementSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('journey', 'coverage_status', 'status')
    required_permissions_by_action = {
        'list': ('trace.view', 'integrity.view'),
        'retrieve': ('trace.view', 'integrity.view'),
        'create': ('trace.alert.manage',),
        'partial_update': ('trace.alert.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return CareRequirement.objects.none()
        return (
            CareRequirement.objects.select_related('journey__patient', 'order_item__code')
            .prefetch_related('evidences__verified_by__user')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def perform_create(self, serializer):
        req = serializer.save(tenant=self.request.tenant_context.tenant)
        refresh_requirement_status(req)

    def perform_update(self, serializer):
        req = serializer.save()
        refresh_requirement_status(req)


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar evidencias verificadas de requisitos'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar evidencia de requisito'),
    create=extend_schema(
        tags=['Trace'],
        summary='Vincular evidencia XOR prestación/dispensación sin exceder fuente (DB-20)',
        responses={
            201: CareRequirementEvidenceSerializer,
            400: DetailResponseSerializer,
            409: DetailResponseSerializer,
        },
    ),
)
class CareRequirementEvidenceViewSet(viewsets.ModelViewSet):
    serializer_class = CareRequirementEvidenceSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('requirement', 'status')
    required_permissions_by_action = {
        'list': ('trace.view', 'integrity.view'),
        'retrieve': ('trace.view', 'integrity.view'),
        'create': ('trace.alert.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return CareRequirementEvidence.objects.none()
        return CareRequirementEvidence.objects.select_related('verified_by__user').filter(
            tenant=self.request.tenant_context.tenant
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            ev = attach_requirement_evidence(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                requirement=d['requirement'],
                quantity=d['quantity'],
                unit_code=d['unit_code'],
                service_delivery=d.get('service_delivery'),
                dispensation=d.get('dispensation'),
                reason=d.get('reason'),
                request=request,
            )
        except TraceConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except TraceRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(ev).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar línea de tiempo de eventos proyectados'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar evento proyectado'),
    create=extend_schema(tags=['Trace'], summary='Registrar evento proyectado en journey'),
)
class TraceEventViewSet(viewsets.ModelViewSet):
    serializer_class = TraceEventSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('journey', 'requirement', 'event_type')
    required_permissions_by_action = {
        'list': ('trace.view', 'integrity.view'),
        'retrieve': ('trace.view', 'integrity.view'),
        'create': ('trace.alert.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return TraceEvent.objects.none()
        return TraceEvent.objects.select_related('source').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar conciliaciones clínico-financieras (NOVO Integrity)'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar conciliación y evidencias'),
    create=extend_schema(
        tags=['Trace'],
        summary='Evaluar conciliación clínico-financiera con control de cobertura y modalidad (DB-21/DB-22)',
        responses={201: ReconciliationResponseSerializer, 400: DetailResponseSerializer},
    ),
)
class ReconciliationViewSet(viewsets.ModelViewSet):
    serializer_class = ReconciliationSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('requirement', 'invoice_item', 'status')
    required_permissions_by_action = {
        'list': ('integrity.view', 'trace.view'),
        'retrieve': ('integrity.view', 'trace.view'),
        'create': ('integrity.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Reconciliation.objects.none()
        return (
            Reconciliation.objects.select_related('rule', 'coverage')
            .prefetch_related('evidences')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            rec, alert = evaluate_reconciliation(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                rule=d['rule'],
                period_start=d['period_start'],
                period_end=d['period_end'],
                requirement=d.get('requirement'),
                invoice_item=d.get('invoice_item'),
                coverage=d.get('coverage'),
                supersedes=d.get('supersedes'),
                request=request,
            )
        except TraceRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'reconciliation': ReconciliationSerializer(rec, context={'request': request}).data,
                'alert': CareAlertSerializer(alert, context={'request': request}).data if alert else None,
            },
            status=status.HTTP_201_CREATED,
        )


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar alertas operativas y financieras'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar alerta y su historial de acciones'),
)
class CareAlertViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CareAlertSerializer
    permission_classes = [HasAnyTenantPermission]
    filterset_fields = ('status', 'severity', 'assigned_to')
    required_permissions_by_action = {
        'list': ('trace.view', 'integrity.view'),
        'retrieve': ('trace.view', 'integrity.view'),
        'act': ('trace.alert.manage', 'integrity.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return CareAlert.objects.none()
        return (
            CareAlert.objects.select_related('rule', 'assigned_to__user')
            .prefetch_related('actions__actor__user')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    @extend_schema(
        tags=['Trace'],
        summary='Registrar acción humana sobre alerta (asignar, investigar, escalar, resolver o descartar, DB-23)',
        request=CareAlertActionInputSerializer,
        responses={200: CareAlertActionResponseSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='act')
    def act(self, request, pk=None):
        alert = self.get_object()
        serializer = CareAlertActionInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data

        assigned_to = None
        if d.get('assigned_to'):
            assigned_to = Membership.objects.filter(
                tenant=request.tenant_context.tenant, id=d['assigned_to']
            ).first()
            if assigned_to is None:
                return Response(
                    {'detail': 'Responsable no válido en este tenant.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        evidence = None
        if d.get('evidence'):
            evidence = Document.objects.filter(
                tenant=request.tenant_context.tenant, id=d['evidence']
            ).first()
            if evidence is None:
                return Response(
                    {'detail': 'Soporte documental no válido en este tenant.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            updated, action_obj = act_on_care_alert(
                alert=alert,
                actor_membership=request.tenant_context.membership,
                action_type=d['action_type'],
                reason=d['reason'],
                assigned_to=assigned_to,
                evidence=evidence,
                request=request,
            )
        except TraceRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'alert': CareAlertSerializer(updated, context={'request': request}).data,
                'action': self.get_serializer(updated).data['actions'][-1]
                if updated.actions.exists()
                else {'id': str(action_obj.id)},
            },
            status=status.HTTP_200_OK,
        )


@extend_schema_view(
    list=extend_schema(tags=['Trace'], summary='Listar indicadores agregados protegidos (DB-30)'),
    retrieve=extend_schema(tags=['Trace'], summary='Consultar indicador agregado'),
    create=extend_schema(tags=['Trace'], summary='Registrar corte de indicador institucional'),
)
class MetricSnapshotViewSet(viewsets.ModelViewSet):
    serializer_class = MetricSnapshotSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('metric_key', 'metric_version')
    required_permissions_by_action = {
        'list': ('analytics.view', 'trace.view', 'integrity.view'),
        'retrieve': ('analytics.view', 'trace.view', 'integrity.view'),
        'create': ('analytics.view', 'integrity.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return MetricSnapshot.objects.none()
        return MetricSnapshot.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)
