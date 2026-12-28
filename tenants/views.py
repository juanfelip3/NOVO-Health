from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets

from accounts.permissions import HasTenantPermission
from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import Branch
from .serializers import BranchSerializer


@extend_schema_view(
    list=extend_schema(tags=['Branches'], summary='Listar sedes de la institución activa'),
    retrieve=extend_schema(tags=['Branches'], summary='Consultar detalle de una sede'),
    create=extend_schema(tags=['Branches'], summary='Crear sede en la institución activa'),
    partial_update=extend_schema(tags=['Branches'], summary='Actualizar datos de una sede'),
)
class BranchViewSet(viewsets.ModelViewSet):
    serializer_class = BranchSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    required_permissions_by_action = {
        'list': ('core.branch.view',),
        'retrieve': ('core.branch.view',),
        'create': ('core.branch.manage',),
        'partial_update': ('core.branch.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Branch.objects.none()
        return Branch.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        branch = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='branch.create',
            target_type='branch',
            target_id=branch.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'name': branch.name, 'municipality_code': branch.municipality_code},
            request=self.request,
        )

    def perform_update(self, serializer):
        branch = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='branch.update',
            target_type='branch',
            target_id=branch.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'status': branch.status},
            request=self.request,
        )
