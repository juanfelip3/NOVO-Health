from django.core.exceptions import PermissionDenied
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer
from audit.models import AuditEvent
from audit.services import record_audit_event
from practitioners.models import Practitioner

from .models import (
    Authorization,
    Dispensation,
    ExternalIdentifier,
    MedicalOrder,
    OrderItem,
    ServiceDelivery,
    SourceSystem,
)
from .serializers import (
    AuthorizationSerializer,
    CancelOrderSerializer,
    DispensationSerializer,
    ExternalIdentifierSerializer,
    MedicalOrderSerializer,
    OrderItemSerializer,
    ServiceDeliverySerializer,
    SourceSystemSerializer,
    SupersedeOrderSerializer,
)
from .services import (
    OrderConflictError,
    OrderRuleError,
    cancel_medical_order,
    issue_medical_order,
    record_dispensation,
    record_service_delivery,
    reverse_dispensation,
    reverse_service_delivery,
    supersede_medical_order,
)


class HasAnyTenantPermission(HasTenantPermission):
    """Permite acceso si el usuario posee al menos uno de los permisos de la acción."""

    def has_permission(self, request, view) -> bool:
        if not super(HasTenantPermission, self).has_permission(request, view):
            return False

        from accounts.services import resolve_request_context
        from tenants.rls import set_rls_tenant

        context = resolve_request_context(request)
        if context is None:
            return False

        request.tenant_context = context
        set_rls_tenant(context.tenant.id, local=False)
        required = self._get_required_permissions(request, view)
        if not required:
            return True

        allowed = any(perm in context.permissions for perm in required)
        if not allowed:
            record_audit_event(
                tenant=context.tenant,
                actor=context.membership,
                action='access.denied',
                target_type=view.__class__.__name__,
                outcome=AuditEvent.Outcome.DENIED,
                metadata={
                    'path': request.path,
                    'method': request.method,
                    'required_any_permissions': list(required),
                },
                request=request,
            )
        return allowed


@extend_schema_view(
    list=extend_schema(tags=['Orders'], summary='Listar órdenes médicas'),
    retrieve=extend_schema(tags=['Orders'], summary='Consultar orden médica'),
    create=extend_schema(tags=['Orders'], summary='Crear orden médica en borrador'),
)
class MedicalOrderViewSet(viewsets.ModelViewSet):
    serializer_class = MedicalOrderSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('encounter', 'author', 'status')
    required_permissions_by_action = {
        'list': ('clinical.encounter.view', 'clinical.order.manage', 'trace.view'),
        'retrieve': ('clinical.encounter.view', 'clinical.order.manage', 'trace.view'),
        'create': ('clinical.order.manage',),
        'issue': ('clinical.order.manage',),
        'cancel': ('clinical.order.manage',),
        'supersede': ('clinical.order.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return MedicalOrder.objects.none()
        return (
            MedicalOrder.objects.select_related('encounter__patient', 'author')
            .prefetch_related('items__code__release', 'items__order__encounter__patient')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def perform_create(self, serializer):
        order = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='medical_order.create',
            target_type='medical_order',
            target_id=order.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'encounter_id': str(order.encounter_id)},
            request=self.request,
        )

    @extend_schema(
        tags=['Orders'],
        summary='Emitir orden médica definitivamente (bloquea cambios de cantidades/instrucciones, DB-09)',
        request=None,
        responses={200: MedicalOrderSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='issue')
    def issue(self, request, pk=None):
        order = self.get_object()
        try:
            issued = issue_medical_order(
                order=order, actor_membership=request.tenant_context.membership, request=request
            )
        except OrderConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except OrderRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(issued).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['Orders'],
        summary='Cancelar orden médica con motivo y auditoría (DB-09)',
        request=CancelOrderSerializer,
        responses={200: MedicalOrderSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        order = self.get_object()
        serializer = CancelOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            cancelled = cancel_medical_order(
                order=order,
                actor_membership=request.tenant_context.membership,
                reason=serializer.validated_data['reason'],
                request=request,
            )
        except OrderConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except OrderRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(cancelled).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['Orders'],
        summary='Sustituir orden emitida creando nueva versión enlazada en borrador (DB-09)',
        request=SupersedeOrderSerializer,
        responses={201: MedicalOrderSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='supersede')
    def supersede(self, request, pk=None):
        order = self.get_object()
        serializer = SupersedeOrderSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        author_id = serializer.validated_data.get('author')
        author = order.author
        if author_id:
            author = Practitioner.objects.filter(
                tenant=request.tenant_context.tenant, id=author_id
            ).first()
            if author is None:
                return Response(
                    {'detail': 'Profesional autor no válido en este tenant.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        try:
            replacement = supersede_medical_order(
                order=order,
                actor_membership=request.tenant_context.membership,
                author=author,
                request=request,
            )
        except OrderConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(self.get_serializer(replacement).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    list=extend_schema(tags=['Orders'], summary='Listar líneas de órdenes médicas'),
    retrieve=extend_schema(tags=['Orders'], summary='Consultar línea de orden médica'),
    create=extend_schema(tags=['Orders'], summary='Agregar línea CUPS o MEDICAMENTOS a orden en borrador'),
    partial_update=extend_schema(tags=['Orders'], summary='Editar línea en orden borrador (bloqueada tras emisión)'),
    destroy=extend_schema(tags=['Orders'], summary='Eliminar línea en orden borrador'),
)
class OrderItemViewSet(viewsets.ModelViewSet):
    serializer_class = OrderItemSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']
    filterset_fields = ('order', 'kind', 'status')
    required_permissions_by_action = {
        'list': (
            'clinical.encounter.view',
            'clinical.order.manage',
            'clinical.delivery.manage',
            'pharmacy.dispensation.manage',
            'trace.view',
        ),
        'retrieve': (
            'clinical.encounter.view',
            'clinical.order.manage',
            'clinical.delivery.manage',
            'pharmacy.dispensation.manage',
            'trace.view',
        ),
        'create': ('clinical.order.manage',),
        'partial_update': ('clinical.order.manage',),
        'destroy': ('clinical.order.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return OrderItem.objects.none()
        return OrderItem.objects.select_related(
            'code__release', 'order__encounter__patient'
        ).filter(tenant=self.request.tenant_context.tenant)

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
    list=extend_schema(tags=['Orders'], summary='Listar autorizaciones de líneas ordenadas'),
    retrieve=extend_schema(tags=['Orders'], summary='Consultar autorización'),
    create=extend_schema(tags=['Orders'], summary='Registrar autorización de línea de orden'),
    partial_update=extend_schema(tags=['Orders'], summary='Actualizar estado o vigencia de autorización'),
)
class AuthorizationViewSet(viewsets.ModelViewSet):
    serializer_class = AuthorizationSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('order_item', 'payer', 'status')
    required_permissions_by_action = {
        'list': ('admissions.manage', 'clinical.encounter.view', 'trace.view'),
        'retrieve': ('admissions.manage', 'clinical.encounter.view', 'trace.view'),
        'create': ('admissions.manage', 'clinical.order.manage'),
        'partial_update': ('admissions.manage', 'clinical.order.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Authorization.objects.none()
        return Authorization.objects.select_related('payer', 'order_item').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Orders'], summary='Listar sistemas fuente de trazabilidad'),
    retrieve=extend_schema(tags=['Orders'], summary='Consultar sistema fuente'),
    create=extend_schema(tags=['Orders'], summary='Registrar sistema fuente'),
    partial_update=extend_schema(tags=['Orders'], summary='Actualizar sistema fuente'),
)
class SourceSystemViewSet(viewsets.ModelViewSet):
    serializer_class = SourceSystemSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('source_type', 'active')
    required_permissions_by_action = {
        'list': (
            'clinical.delivery.manage',
            'pharmacy.dispensation.manage',
            'trace.view',
            'core.tenant.view',
        ),
        'retrieve': (
            'clinical.delivery.manage',
            'pharmacy.dispensation.manage',
            'trace.view',
            'core.tenant.view',
        ),
        'create': ('core.tenant.manage', 'clinical.delivery.manage', 'pharmacy.dispensation.manage'),
        'partial_update': ('core.tenant.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return SourceSystem.objects.none()
        return SourceSystem.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Orders'], summary='Listar mapeos de identificadores externos'),
    retrieve=extend_schema(tags=['Orders'], summary='Consultar identificador externo'),
    create=extend_schema(tags=['Orders'], summary='Registrar mapeo de identificador externo'),
)
class ExternalIdentifierViewSet(viewsets.ModelViewSet):
    serializer_class = ExternalIdentifierSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('source', 'entity_type', 'internal_id')
    required_permissions_by_action = {
        'list': ('clinical.delivery.manage', 'pharmacy.dispensation.manage', 'trace.view'),
        'retrieve': ('clinical.delivery.manage', 'pharmacy.dispensation.manage', 'trace.view'),
        'create': ('clinical.delivery.manage', 'pharmacy.dispensation.manage'),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ExternalIdentifier.objects.none()
        return ExternalIdentifier.objects.select_related('source').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Orders'], summary='Listar prestaciones efectivas'),
    retrieve=extend_schema(tags=['Orders'], summary='Consultar prestación efectiva'),
    create=extend_schema(
        tags=['Orders'],
        summary='Registrar prestación efectiva con deduplicación por fuente y clave externa (DB-10)',
        responses={201: ServiceDeliverySerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    ),
)
class ServiceDeliveryViewSet(viewsets.ModelViewSet):
    serializer_class = ServiceDeliverySerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('patient', 'order_item', 'status', 'source')
    required_permissions_by_action = {
        'list': ('clinical.delivery.manage', 'clinical.encounter.view', 'trace.view', 'billing.view'),
        'retrieve': ('clinical.delivery.manage', 'clinical.encounter.view', 'trace.view', 'billing.view'),
        'create': ('clinical.delivery.manage',),
        'reverse': ('clinical.delivery.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ServiceDelivery.objects.none()
        return ServiceDelivery.objects.select_related('patient', 'code', 'source').filter(
            tenant=self.request.tenant_context.tenant
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            delivery = record_service_delivery(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                data=serializer.validated_data,
                request=request,
            )
        except OrderConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except OrderRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(delivery).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=['Orders'],
        summary='Registrar reverso explícito único de una prestación confirmada (DB-11)',
        request=None,
        responses={201: ServiceDeliverySerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='reverse')
    def reverse(self, request, pk=None):
        delivery = self.get_object()
        try:
            reversal = reverse_service_delivery(
                delivery=delivery,
                actor_membership=request.tenant_context.membership,
                request=request,
            )
        except OrderConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except OrderRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(reversal).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    list=extend_schema(tags=['Orders'], summary='Listar dispensaciones farmacéuticas'),
    retrieve=extend_schema(tags=['Orders'], summary='Consultar dispensación farmacéutica'),
    create=extend_schema(
        tags=['Orders'],
        summary='Registrar dispensación con deduplicación por fuente y clave externa (DB-10)',
        responses={201: DispensationSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    ),
)
class DispensationViewSet(viewsets.ModelViewSet):
    serializer_class = DispensationSerializer
    permission_classes = [HasAnyTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('patient', 'order_item', 'status', 'source')
    required_permissions_by_action = {
        'list': ('pharmacy.dispensation.manage', 'clinical.encounter.view', 'trace.view', 'billing.view'),
        'retrieve': (
            'pharmacy.dispensation.manage',
            'clinical.encounter.view',
            'trace.view',
            'billing.view',
        ),
        'create': ('pharmacy.dispensation.manage',),
        'reverse': ('pharmacy.dispensation.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Dispensation.objects.none()
        return Dispensation.objects.select_related('patient', 'medication_code', 'source').filter(
            tenant=self.request.tenant_context.tenant
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            disp = record_dispensation(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                data=serializer.validated_data,
                request=request,
            )
        except OrderConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except OrderRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(disp).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=['Orders'],
        summary='Registrar reverso explícito único de una dispensación confirmada (DB-11)',
        request=None,
        responses={201: DispensationSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='reverse')
    def reverse(self, request, pk=None):
        dispensation = self.get_object()
        try:
            reversal = reverse_dispensation(
                dispensation=dispensation,
                actor_membership=request.tenant_context.membership,
                request=request,
            )
        except OrderConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except OrderRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(reversal).data, status=status.HTTP_201_CREATED)
