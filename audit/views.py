from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets

from accounts.permissions import HasTenantPermission

from .models import AuditEvent
from .serializers import AuditEventSerializer


@extend_schema_view(
    list=extend_schema(tags=['Audit'], summary='Consultar bitácora de auditoría institucional'),
    retrieve=extend_schema(tags=['Audit'], summary='Consultar detalle de un evento de auditoría'),
)
class AuditEventViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AuditEventSerializer
    permission_classes = [HasTenantPermission]
    required_permissions_by_action = {
        'list': ('core.audit.view',),
        'retrieve': ('core.audit.view',),
    }
    filterset_fields = ('action', 'outcome', 'target_type', 'target_id', 'correlation_id')

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return AuditEvent.objects.none()
        return AuditEvent.objects.select_related('actor__user').filter(
            tenant=self.request.tenant_context.tenant
        )
