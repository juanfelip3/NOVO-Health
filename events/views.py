from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer
from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import OutboxEvent
from .serializers import OutboxEventSerializer


@extend_schema_view(
    list=extend_schema(tags=['Events'], summary='Listar eventos outbox de la institución activa'),
    retrieve=extend_schema(tags=['Events'], summary='Consultar detalle de un evento outbox'),
)
class OutboxEventViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OutboxEventSerializer
    permission_classes = [HasTenantPermission]
    filterset_fields = ('publish_status', 'event_type', 'aggregate_type', 'correlation_id')
    required_permissions_by_action = {
        'list': ('core.audit.view',),
        'retrieve': ('core.audit.view',),
        'replay': ('core.tenant.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return OutboxEvent.objects.none()
        return OutboxEvent.objects.filter(tenant=self.request.tenant_context.tenant)

    @extend_schema(
        tags=['Events'],
        summary='Reencolar manualmente un evento en fallo permanente (dead)',
        request=None,
        responses={
            200: OutboxEventSerializer,
            400: DetailResponseSerializer,
        },
    )
    @action(detail=True, methods=['post'], url_path='replay')
    def replay(self, request, pk=None):
        event = self.get_object()
        if event.publish_status != OutboxEvent.PublishStatus.DEAD:
            return Response(
                {'detail': 'Solo pueden reencolarse eventos en estado dead.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        event.publish_status = OutboxEvent.PublishStatus.PENDING
        event.lease_until = None
        event.attempts = 0
        event.last_error = ''
        event.save(
            update_fields=['publish_status', 'lease_until', 'attempts', 'last_error', 'updated_at']
        )

        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='outbox.replay',
            target_type='outbox_event',
            target_id=event.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'event_type': event.event_type},
            request=request,
        )
        return Response(self.get_serializer(event).data, status=status.HTTP_200_OK)
