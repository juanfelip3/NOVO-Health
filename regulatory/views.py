from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.serializers import DetailResponseSerializer
from orders.views import HasAnyTenantPermission

from .models import (
    IntegrationConfig,
    IntegrationOperation,
    RdaDocument,
    RdaSubmission,
    RegulatoryRelease,
    RipsDocument,
    RipsSubmission,
    ValidationRule,
    ValidationRun,
)
from .serializers import (
    IntegrationConfigSerializer,
    IntegrationOperationSerializer,
    RdaDocumentSerializer,
    RdaSubmissionSerializer,
    RegulatoryReleaseSerializer,
    RipsDocumentSerializer,
    RipsSubmissionSerializer,
    ValidationRuleSerializer,
    ValidationRunSerializer,
)
from .services import (
    RegulatoryConflictError,
    RegulatoryRuleError,
    create_idempotent_operation,
    generate_rda_document,
    generate_rips_document,
    prevalidate_rda_document,
    prevalidate_rips_document,
)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar versiones normativas (RIPS/FEV/FHIR/TRACE)'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar versión normativa'),
    create=extend_schema(tags=['Regulatory'], summary='Registrar borrador de versión normativa'),
)
class RegulatoryReleaseViewSet(viewsets.ModelViewSet):
    serializer_class = RegulatoryReleaseSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('standard', 'status')
    required_permissions_by_action = {
        'list': ('rips.manage', 'interoperability.manage', 'billing.view', 'core.catalog.view'),
        'retrieve': ('rips.manage', 'interoperability.manage', 'billing.view', 'core.catalog.view'),
        'create': ('rips.manage', 'interoperability.manage'),
        'approve': ('rips.manage', 'interoperability.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RegulatoryRelease.objects.none()
        return RegulatoryRelease.objects.prefetch_related('rules').all()

    @extend_schema(
        tags=['Regulatory'],
        summary='Aprobar release normativo (lo vuelve inmutable)',
        request=None,
        responses={200: RegulatoryReleaseSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='approve')
    def approve(self, request, pk=None):
        release = self.get_object()
        if release.status != RegulatoryRelease.Status.DRAFT:
            return Response(
                {'detail': 'Solo pueden aprobarse releases en estado draft.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        release.status = RegulatoryRelease.Status.APPROVED
        release.save()
        return Response(self.get_serializer(release).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar reglas de validación por release'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar regla de validación'),
    create=extend_schema(tags=['Regulatory'], summary='Agregar regla a release en borrador'),
)
class ValidationRuleViewSet(viewsets.ModelViewSet):
    serializer_class = ValidationRuleSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('release', 'origin', 'severity')
    required_permissions_by_action = {
        'list': ('rips.manage', 'interoperability.manage', 'billing.view', 'core.catalog.view'),
        'retrieve': ('rips.manage', 'interoperability.manage', 'billing.view', 'core.catalog.view'),
        'create': ('rips.manage', 'interoperability.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ValidationRule.objects.none()
        return ValidationRule.objects.select_related('release').all()


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar configuraciones de integración externa'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar configuración de integración'),
    create=extend_schema(tags=['Regulatory'], summary='Crear configuración externa (solo secret_ref lógico)'),
    partial_update=extend_schema(tags=['Regulatory'], summary='Actualizar configuración externa'),
)
class IntegrationConfigViewSet(viewsets.ModelViewSet):
    serializer_class = IntegrationConfigSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('environment', 'adapter_key', 'enabled')
    required_permissions_by_action = {
        'list': ('interoperability.manage', 'rips.manage', 'core.tenant.view'),
        'retrieve': ('interoperability.manage', 'rips.manage', 'core.tenant.view'),
        'create': ('interoperability.manage', 'core.tenant.manage'),
        'partial_update': ('interoperability.manage', 'core.tenant.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return IntegrationConfig.objects.none()
        return IntegrationConfig.objects.select_related('source').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar operaciones externas durables (DB-25)'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar operación externa'),
    create=extend_schema(
        tags=['Regulatory'],
        summary='Encolar operación externa idempotente (DB-25)',
        responses={
            201: IntegrationOperationSerializer,
            400: DetailResponseSerializer,
            409: DetailResponseSerializer,
        },
    ),
)
class IntegrationOperationViewSet(viewsets.ModelViewSet):
    serializer_class = IntegrationOperationSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('config', 'operation_type', 'status')
    required_permissions_by_action = {
        'list': ('interoperability.manage', 'rips.manage', 'core.audit.view'),
        'retrieve': ('interoperability.manage', 'rips.manage', 'core.audit.view'),
        'create': ('interoperability.manage', 'rips.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return IntegrationOperation.objects.none()
        return (
            IntegrationOperation.objects.select_related('config')
            .prefetch_related('attempts')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            op = create_idempotent_operation(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                config=d['config'],
                operation_type=d['operation_type'],
                idempotency_key=d['idempotency_key'],
                request_document=d.get('request_document'),
                request=request,
            )
        except RegulatoryConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except RegulatoryRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(op).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar documentos RIPS JSON versionados'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar documento RIPS'),
    create=extend_schema(
        tags=['Regulatory'],
        summary='Generar JSON conceptual RIPS versionado sin fabricar CUV (DB-17)',
        responses={201: RipsDocumentSerializer, 400: DetailResponseSerializer},
    ),
)
class RipsDocumentViewSet(viewsets.ModelViewSet):
    serializer_class = RipsDocumentSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('invoice', 'status', 'release')
    required_permissions_by_action = {
        'list': ('rips.manage', 'billing.view'),
        'retrieve': ('rips.manage', 'billing.view'),
        'create': ('rips.manage',),
        'prevalidate': ('rips.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RipsDocument.objects.none()
        return RipsDocument.objects.select_related('invoice', 'release', 'json_document').filter(
            tenant=self.request.tenant_context.tenant
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            rips = generate_rips_document(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                release=d['release'],
                invoice=d.get('invoice'),
                adjustment=d.get('adjustment'),
                transaction_kind=d.get('transaction_kind', 'fev_rips_ambulatory'),
                previous=d.get('previous'),
                request=request,
            )
        except RegulatoryRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(rips).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=['Regulatory'],
        summary='Ejecutar prevalidación local reproducible de RIPS (DB-19)',
        request=None,
        responses={200: ValidationRunSerializer},
    )
    @action(detail=True, methods=['post'], url_path='prevalidate')
    def prevalidate(self, request, pk=None):
        rips = self.get_object()
        run = prevalidate_rips_document(
            tenant=request.tenant_context.tenant,
            actor_membership=request.tenant_context.membership,
            rips_doc=rips,
            request=request,
        )
        return Response(ValidationRunSerializer(run, context={'request': request}).data)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar envíos RIPS ante MUV'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar envío RIPS'),
    create=extend_schema(tags=['Regulatory'], summary='Registrar intento de envío RIPS (CUV solo con evidencia oficial, DB-17)'),
)
class RipsSubmissionViewSet(viewsets.ModelViewSet):
    serializer_class = RipsSubmissionSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('rips', 'status')
    required_permissions_by_action = {
        'list': ('rips.manage', 'billing.view'),
        'retrieve': ('rips.manage', 'billing.view'),
        'create': ('rips.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RipsSubmission.objects.none()
        return RipsSubmission.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar documentos RDA/FHIR versionados'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar documento RDA'),
    create=extend_schema(
        tags=['Regulatory'],
        summary='Generar Bundle FHIR RDA versionado validando paciente/perfil (DB-18)',
        responses={201: RdaDocumentSerializer, 400: DetailResponseSerializer},
    ),
)
class RdaDocumentViewSet(viewsets.ModelViewSet):
    serializer_class = RdaDocumentSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('patient', 'encounter', 'kind', 'status')
    required_permissions_by_action = {
        'list': ('interoperability.manage', 'clinical.encounter.view'),
        'retrieve': ('interoperability.manage', 'clinical.encounter.view'),
        'create': ('interoperability.manage',),
        'prevalidate': ('interoperability.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RdaDocument.objects.none()
        return RdaDocument.objects.select_related('patient', 'release', 'payload_document').filter(
            tenant=self.request.tenant_context.tenant
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            rda = generate_rda_document(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                release=d['release'],
                patient=d['patient'],
                kind=d['kind'],
                encounter=d.get('encounter'),
                dispensation=d.get('dispensation'),
                previous=d.get('previous'),
                request=request,
            )
        except RegulatoryRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(rda).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=['Regulatory'],
        summary='Ejecutar prevalidación local reproducible de RDA/FHIR (DB-19)',
        request=None,
        responses={200: ValidationRunSerializer},
    )
    @action(detail=True, methods=['post'], url_path='prevalidate')
    def prevalidate(self, request, pk=None):
        rda = self.get_object()
        run = prevalidate_rda_document(
            tenant=request.tenant_context.tenant,
            actor_membership=request.tenant_context.membership,
            rda_doc=rda,
            request=request,
        )
        return Response(ValidationRunSerializer(run, context={'request': request}).data)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar envíos RDA ante IHCE'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar envío RDA'),
    create=extend_schema(tags=['Regulatory'], summary='Registrar intento de transmisión RDA'),
)
class RdaSubmissionViewSet(viewsets.ModelViewSet):
    serializer_class = RdaSubmissionSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('rda', 'status')
    required_permissions_by_action = {
        'list': ('interoperability.manage', 'clinical.encounter.view'),
        'retrieve': ('interoperability.manage', 'clinical.encounter.view'),
        'create': ('interoperability.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RdaSubmission.objects.none()
        return RdaSubmission.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Regulatory'], summary='Listar ejecuciones reproducibles de validación'),
    retrieve=extend_schema(tags=['Regulatory'], summary='Consultar ejecución de validación y hallazgos'),
    create=extend_schema(tags=['Regulatory'], summary='Registrar ejecución de validación (XOR RIPS/RDA, DB-19)'),
)
class ValidationRunViewSet(viewsets.ModelViewSet):
    serializer_class = ValidationRunSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('rips', 'rda', 'origin', 'status')
    required_permissions_by_action = {
        'list': ('rips.manage', 'interoperability.manage', 'billing.view', 'analytics.view'),
        'retrieve': ('rips.manage', 'interoperability.manage', 'billing.view', 'analytics.view'),
        'create': ('rips.manage', 'interoperability.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ValidationRun.objects.none()
        return (
            ValidationRun.objects.select_related('release')
            .prefetch_related('results')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)
