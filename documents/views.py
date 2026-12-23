from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer
from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import Document
from .serializers import DocumentSerializer, DocumentUpdateSerializer, DocumentUploadSerializer
from .storage import (
    DocumentIntegrityError,
    DocumentValidationError,
    read_and_verify_private_document,
    store_private_document,
)


@extend_schema_view(
    list=extend_schema(tags=['Documents'], summary='Listar documentos privados de la institución'),
    retrieve=extend_schema(tags=['Documents'], summary='Consultar metadatos de un documento'),
    create=extend_schema(
        tags=['Documents'],
        summary='Cargar documento privado versionado con verificación MIME y SHA-256',
        request=DocumentUploadSerializer,
        responses={201: DocumentSerializer, 400: DetailResponseSerializer},
    ),
    partial_update=extend_schema(
        tags=['Documents'],
        summary='Actualizar retención o bloqueo legal (legal_hold) de un documento',
        request=DocumentUpdateSerializer,
        responses={200: DocumentSerializer},
    ),
)
class DocumentViewSet(viewsets.ModelViewSet):
    permission_classes = [HasTenantPermission]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('classification', 'legal_hold')
    required_permissions_by_action = {
        'list': ('core.document.view',),
        'retrieve': ('core.document.view',),
        'create': ('core.document.manage',),
        'partial_update': ('core.document.manage',),
        'download': ('core.document.view',),
    }

    def get_serializer_class(self):
        if self.action == 'create':
            return DocumentUploadSerializer
        if self.action == 'partial_update':
            return DocumentUpdateSerializer
        return DocumentSerializer

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Document.objects.none()
        return Document.objects.filter(tenant=self.request.tenant_context.tenant)

    def create(self, request, *args, **kwargs):
        upload_serializer = DocumentUploadSerializer(data=request.data)
        upload_serializer.is_valid(raise_exception=True)

        tenant = request.tenant_context.tenant
        previous_version = None
        previous_id = upload_serializer.validated_data.get('previous_version')
        if previous_id is not None:
            try:
                previous_version = Document.objects.get(id=previous_id, tenant=tenant)
            except Document.DoesNotExist:
                return Response(
                    {'detail': 'La versión anterior indicada no existe en esta institución.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        uploaded = upload_serializer.validated_data['file']
        raw_bytes = uploaded.read()
        try:
            stored = store_private_document(
                tenant_id=tenant.id,
                data=raw_bytes,
                filename=uploaded.name,
                declared_content_type=getattr(uploaded, 'content_type', None),
            )
        except DocumentValidationError as exc:
            record_audit_event(
                tenant=tenant,
                actor=request.tenant_context.membership,
                action='document.upload',
                target_type='document',
                outcome=AuditEvent.Outcome.FAILED,
                metadata={'reason': str(exc)},
                request=request,
            )
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        document = Document.objects.create(
            tenant=tenant,
            storage_key=stored.storage_key,
            original_filename=stored.original_filename,
            media_type=stored.media_type,
            size_bytes=stored.size_bytes,
            sha256=stored.sha256,
            classification=upload_serializer.validated_data['classification'],
            previous_version=previous_version,
            retention_until=upload_serializer.validated_data.get('retention_until'),
            legal_hold=upload_serializer.validated_data.get('legal_hold', False),
        )

        record_audit_event(
            tenant=tenant,
            actor=request.tenant_context.membership,
            action='document.upload',
            target_type='document',
            target_id=document.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={
                'media_type': document.media_type,
                'size_bytes': document.size_bytes,
                'classification': document.classification,
            },
            request=request,
        )

        return Response(DocumentSerializer(document).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        document = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='document.policy.update',
            target_type='document',
            target_id=document.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={
                'legal_hold': document.legal_hold,
                'retention_until': str(document.retention_until)
                if document.retention_until
                else None,
            },
            request=self.request,
        )

    @extend_schema(
        tags=['Documents'],
        summary='Descargar documento privado verificando integridad SHA-256',
        responses={
            (200, 'application/octet-stream'): OpenApiTypes.BINARY,
            404: DetailResponseSerializer,
        },
    )
    @action(detail=True, methods=['get'], url_path='download')
    def download(self, request, pk=None):
        document = self.get_object()
        try:
            content = read_and_verify_private_document(
                storage_key=document.storage_key,
                expected_sha256=document.sha256,
            )
        except (FileNotFoundError, DocumentIntegrityError) as exc:
            record_audit_event(
                tenant=request.tenant_context.tenant,
                actor=request.tenant_context.membership,
                action='document.download',
                target_type='document',
                target_id=document.id,
                outcome=AuditEvent.Outcome.FAILED,
                metadata={'reason': str(exc)},
                request=request,
            )
            return Response(
                {'detail': 'No fue posible verificar la integridad del documento.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='document.download',
            target_type='document',
            target_id=document.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'sha256': document.sha256},
            request=request,
        )

        filename = document.original_filename or f'{document.id}'
        response = HttpResponse(content, content_type=document.media_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['X-Document-SHA256'] = document.sha256
        return response
