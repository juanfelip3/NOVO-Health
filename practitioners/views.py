from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets

from accounts.permissions import HasTenantPermission
from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import Practitioner, PractitionerService, Service
from .serializers import (
    PractitionerSerializer,
    PractitionerServiceSerializer,
    ServiceSerializer,
)


@extend_schema_view(
    list=extend_schema(tags=['Practitioners'], summary='Listar profesionales de salud de la institución'),
    retrieve=extend_schema(tags=['Practitioners'], summary='Consultar detalle de un profesional'),
    create=extend_schema(tags=['Practitioners'], summary='Registrar profesional de salud'),
    partial_update=extend_schema(tags=['Practitioners'], summary='Actualizar datos o estado de profesional'),
)
class PractitionerViewSet(viewsets.ModelViewSet):
    serializer_class = PractitionerSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('status', 'specialty_code', 'id_type')
    required_permissions_by_action = {
        'list': ('core.practitioner.view',),
        'retrieve': ('core.practitioner.view',),
        'create': ('core.practitioner.manage',),
        'partial_update': ('core.practitioner.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Practitioner.objects.none()
        return Practitioner.objects.select_related('membership__user').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        practitioner = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='practitioner.create',
            target_type='practitioner',
            target_id=practitioner.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'status': practitioner.status, 'specialty_code': practitioner.specialty_code},
            request=self.request,
        )

    def perform_update(self, serializer):
        practitioner = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='practitioner.update',
            target_type='practitioner',
            target_id=practitioner.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'status': practitioner.status},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Practitioners'], summary='Listar servicios ofertados por sede'),
    retrieve=extend_schema(tags=['Practitioners'], summary='Consultar detalle de un servicio'),
    create=extend_schema(tags=['Practitioners'], summary='Registrar servicio en una sede'),
    partial_update=extend_schema(tags=['Practitioners'], summary='Actualizar configuración de un servicio'),
)
class ServiceViewSet(viewsets.ModelViewSet):
    serializer_class = ServiceSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('branch', 'modality_code', 'active')
    required_permissions_by_action = {
        'list': ('core.practitioner.view',),
        'retrieve': ('core.practitioner.view',),
        'create': ('core.practitioner.manage',),
        'partial_update': ('core.practitioner.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Service.objects.none()
        return Service.objects.select_related('branch').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        service = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='service.create',
            target_type='service',
            target_id=service.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'service_code': service.service_code, 'branch_id': str(service.branch_id)},
            request=self.request,
        )

    def perform_update(self, serializer):
        service = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='service.update',
            target_type='service',
            target_id=service.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'active': service.active},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Practitioners'], summary='Listar asignaciones de profesionales a servicios'),
    retrieve=extend_schema(tags=['Practitioners'], summary='Consultar detalle de una asignación'),
    create=extend_schema(tags=['Practitioners'], summary='Asignar profesional a un servicio con vigencia'),
    partial_update=extend_schema(tags=['Practitioners'], summary='Actualizar vigencia de una asignación'),
)
class PractitionerServiceViewSet(viewsets.ModelViewSet):
    serializer_class = PractitionerServiceSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('practitioner', 'service')
    required_permissions_by_action = {
        'list': ('core.practitioner.view',),
        'retrieve': ('core.practitioner.view',),
        'create': ('core.practitioner.manage',),
        'partial_update': ('core.practitioner.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return PractitionerService.objects.none()
        return PractitionerService.objects.select_related(
            'practitioner', 'service__branch'
        ).filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        assignment = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='practitioner_service.create',
            target_type='practitioner_service',
            target_id=assignment.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={
                'practitioner_id': str(assignment.practitioner_id),
                'service_id': str(assignment.service_id),
            },
            request=self.request,
        )

    def perform_update(self, serializer):
        assignment = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='practitioner_service.update',
            target_type='practitioner_service',
            target_id=assignment.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'valid_to': str(assignment.valid_to) if assignment.valid_to else None},
            request=self.request,
        )
