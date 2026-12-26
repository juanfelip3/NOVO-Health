from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer
from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import CatalogItem, CatalogRelease
from .serializers import (
    CatalogImportResultSerializer,
    CatalogItemSerializer,
    CatalogItemsImportSerializer,
    CatalogReleaseSerializer,
    CatalogRetireSerializer,
)
from .services import import_catalog_items


@extend_schema_view(
    list=extend_schema(tags=['Catalogs'], summary='Listar versiones de catálogos globales'),
    retrieve=extend_schema(tags=['Catalogs'], summary='Consultar detalle de una versión de catálogo'),
    create=extend_schema(tags=['Catalogs'], summary='Registrar nueva versión de catálogo en borrador'),
)
class CatalogReleaseViewSet(viewsets.ModelViewSet):
    serializer_class = CatalogReleaseSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('catalog_key', 'status', 'version')
    required_permissions_by_action = {
        'list': ('core.catalog.view',),
        'retrieve': ('core.catalog.view',),
        'create': ('core.catalog.manage',),
        'import_items': ('core.catalog.manage',),
        'approve': ('core.catalog.manage',),
        'retire': ('core.catalog.manage',),
    }

    def get_queryset(self):
        return CatalogRelease.objects.all()

    def perform_create(self, serializer):
        release = serializer.save(status=CatalogRelease.Status.DRAFT)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='catalog.release.create',
            target_type='catalog_release',
            target_id=release.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'catalog_key': release.catalog_key, 'version': release.version},
            request=self.request,
        )

    @extend_schema(
        tags=['Catalogs'],
        summary='Importar lote de códigos en una versión en borrador',
        request=CatalogItemsImportSerializer,
        responses={201: CatalogImportResultSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='import-items')
    def import_items(self, request, pk=None):
        release = self.get_object()
        serializer = CatalogItemsImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            count = import_catalog_items(release, serializer.validated_data['items'])
        except (PermissionDenied, ValidationError) as exc:
            detail = exc.messages[0] if isinstance(exc, ValidationError) and exc.messages else str(exc)
            return Response({'detail': detail}, status=status.HTTP_400_BAD_REQUEST)

        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='catalog.items.import',
            target_type='catalog_release',
            target_id=release.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'catalog_key': release.catalog_key, 'imported_count': count},
            request=request,
        )
        return Response(
            {'imported_count': count, 'release_id': str(release.id)},
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        tags=['Catalogs'],
        summary='Aprobar versión de catálogo (la vuelve inmutable)',
        request=None,
        responses={200: CatalogReleaseSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='approve')
    def approve(self, request, pk=None):
        release = self.get_object()
        if release.status != CatalogRelease.Status.DRAFT:
            return Response(
                {'detail': 'Solo se pueden aprobar versiones en estado draft.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not release.items.exists():
            return Response(
                {'detail': 'No se puede aprobar una versión sin códigos cargados.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        release.status = CatalogRelease.Status.APPROVED
        try:
            release.save()
        except (PermissionDenied, ValidationError) as exc:
            detail = (
                next(iter(exc.message_dict.values()))[0]
                if isinstance(exc, ValidationError) and hasattr(exc, 'message_dict')
                else str(exc)
            )
            return Response({'detail': detail}, status=status.HTTP_400_BAD_REQUEST)

        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='catalog.release.approve',
            target_type='catalog_release',
            target_id=release.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'catalog_key': release.catalog_key, 'version': release.version},
            request=request,
        )
        return Response(self.get_serializer(release).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['Catalogs'],
        summary='Retirar versión aprobada de catálogo sin eliminar histórico',
        request=CatalogRetireSerializer,
        responses={200: CatalogReleaseSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='retire')
    def retire(self, request, pk=None):
        release = self.get_object()
        if release.status != CatalogRelease.Status.APPROVED:
            return Response(
                {'detail': 'Solo se pueden retirar versiones en estado approved.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = CatalogRetireSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)

        if serializer.validated_data.get('valid_to') is not None:
            release.valid_to = serializer.validated_data['valid_to']
        release.status = CatalogRelease.Status.RETIRED
        try:
            release.save()
        except (PermissionDenied, ValidationError) as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='catalog.release.retire',
            target_type='catalog_release',
            target_id=release.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'catalog_key': release.catalog_key, 'version': release.version},
            request=request,
        )
        return Response(self.get_serializer(release).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(
        tags=['Catalogs'],
        summary='Buscar códigos de catálogos versionados',
        parameters=[
            OpenApiParameter('catalog_key', str, description='Clave de catálogo (CIE10, CUPS, etc.)'),
            OpenApiParameter('search', str, description='Texto a buscar en código o descripción'),
            OpenApiParameter('on_date', date, description='Filtrar solo versiones aprobadas vigentes en fecha (YYYY-MM-DD)'),
        ],
    ),
    retrieve=extend_schema(tags=['Catalogs'], summary='Consultar detalle de un código de catálogo'),
)
class CatalogItemViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CatalogItemSerializer
    permission_classes = [HasTenantPermission]
    filterset_fields = ('release', 'code')
    required_permissions_by_action = {
        'list': ('core.catalog.view',),
        'retrieve': ('core.catalog.view',),
    }

    def get_queryset(self):
        qs = CatalogItem.objects.select_related('release').all()
        if getattr(self, 'swagger_fake_view', False):
            return qs.none()

        catalog_key = self.request.query_params.get('catalog_key')
        if catalog_key:
            qs = qs.filter(release__catalog_key=catalog_key.strip().upper())

        search = self.request.query_params.get('search')
        if search:
            term = search.strip()
            qs = qs.filter(Q(code__icontains=term) | Q(label__icontains=term))

        on_date_raw = self.request.query_params.get('on_date')
        if on_date_raw:
            try:
                target_date = date.fromisoformat(on_date_raw.strip())
                qs = qs.filter(
                    release__status=CatalogRelease.Status.APPROVED,
                    release__valid_from__lte=target_date,
                ).filter(Q(release__valid_to__isnull=True) | Q(release__valid_to__gte=target_date))
            except ValueError:
                return qs.none()

        return qs
