from datetime import date

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer
from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import Admission, Appointment, ScheduleBlock
from .serializers import (
    AdmissionSerializer,
    AppointmentSerializer,
    CancelAppointmentSerializer,
    RescheduleAppointmentSerializer,
    ScheduleBlockSerializer,
)
from .services import (
    ScheduleConflictError,
    ScheduleRuleError,
    book_appointment,
    reschedule_appointment,
)


@extend_schema_view(
    list=extend_schema(tags=['Scheduling'], summary='Listar bloques de disponibilidad o bloqueo'),
    retrieve=extend_schema(tags=['Scheduling'], summary='Consultar detalle de un bloque de agenda'),
    create=extend_schema(tags=['Scheduling'], summary='Crear bloque de disponibilidad o indisponibilidad'),
    partial_update=extend_schema(tags=['Scheduling'], summary='Actualizar o cancelar bloque de agenda'),
)
class ScheduleBlockViewSet(viewsets.ModelViewSet):
    serializer_class = ScheduleBlockSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('practitioner', 'service', 'kind', 'status')
    required_permissions_by_action = {
        'list': ('scheduling.view',),
        'retrieve': ('scheduling.view',),
        'create': ('scheduling.manage',),
        'partial_update': ('scheduling.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ScheduleBlock.objects.none()
        return ScheduleBlock.objects.select_related('practitioner', 'service').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        block = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='schedule_block.create',
            target_type='schedule_block',
            target_id=block.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'kind': block.kind, 'practitioner_id': str(block.practitioner_id)},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(
        tags=['Scheduling'],
        summary='Listar citas de la institución activa',
        parameters=[
            OpenApiParameter('date', date, description='Filtrar citas por fecha (YYYY-MM-DD)'),
        ],
    ),
    retrieve=extend_schema(tags=['Scheduling'], summary='Consultar detalle de una cita'),
    create=extend_schema(
        tags=['Scheduling'],
        summary='Reservar cita con control transaccional de conflictos (DB-05)',
        responses={
            201: AppointmentSerializer,
            400: DetailResponseSerializer,
            409: DetailResponseSerializer,
        },
    ),
)
class AppointmentViewSet(viewsets.ModelViewSet):
    serializer_class = AppointmentSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('practitioner', 'patient', 'service', 'status')
    required_permissions_by_action = {
        'list': ('scheduling.view',),
        'retrieve': ('scheduling.view',),
        'create': ('scheduling.manage',),
        'reschedule': ('scheduling.manage',),
        'cancel': ('scheduling.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Appointment.objects.none()
        qs = Appointment.objects.select_related(
            'patient', 'practitioner', 'service__branch'
        ).filter(tenant=self.request.tenant_context.tenant)

        date_raw = self.request.query_params.get('date')
        if date_raw:
            try:
                target_date = date.fromisoformat(date_raw.strip())
                qs = qs.filter(starts_at__date=target_date)
            except ValueError:
                return qs.none()
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        try:
            appointment = book_appointment(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                patient=data['patient'],
                practitioner=data['practitioner'],
                service=data['service'],
                starts_at=data['starts_at'],
                ends_at=data['ends_at'],
                reason=data.get('reason'),
                request=request,
            )
        except ScheduleConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except ScheduleRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(self.get_serializer(appointment).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=['Scheduling'],
        summary='Reprogramar horario de una cita activa',
        request=RescheduleAppointmentSerializer,
        responses={
            200: AppointmentSerializer,
            400: DetailResponseSerializer,
            409: DetailResponseSerializer,
        },
    )
    @action(detail=True, methods=['post'], url_path='reschedule')
    def reschedule(self, request, pk=None):
        appointment = self.get_object()
        serializer = RescheduleAppointmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            updated = reschedule_appointment(
                appointment=appointment,
                actor_membership=request.tenant_context.membership,
                starts_at=serializer.validated_data['starts_at'],
                ends_at=serializer.validated_data['ends_at'],
                reason=serializer.validated_data.get('reason'),
                request=request,
            )
        except ScheduleConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except ScheduleRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(self.get_serializer(updated).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['Scheduling'],
        summary='Cancelar una cita programada',
        request=CancelAppointmentSerializer,
        responses={200: AppointmentSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        appointment = self.get_object()
        if appointment.status != Appointment.Status.SCHEDULED:
            return Response(
                {'detail': 'Solo pueden cancelarse citas en estado scheduled.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = CancelAppointmentSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)

        appointment.status = Appointment.Status.CANCELLED
        if serializer.validated_data.get('reason'):
            appointment.reason = serializer.validated_data['reason']
        appointment.save()

        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='appointment.cancel',
            target_type='appointment',
            target_id=appointment.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'patient_id': str(appointment.patient_id)},
            request=request,
        )
        return Response(self.get_serializer(appointment).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(tags=['Scheduling'], summary='Listar admisiones administrativas'),
    retrieve=extend_schema(tags=['Scheduling'], summary='Consultar detalle de una admisión'),
    create=extend_schema(
        tags=['Scheduling'],
        summary='Registrar admisión con o sin cita y estado explícito de cobertura',
    ),
    partial_update=extend_schema(
        tags=['Scheduling'],
        summary='Actualizar pagador o estado de cobertura de una admisión',
    ),
)
class AdmissionViewSet(viewsets.ModelViewSet):
    serializer_class = AdmissionSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('patient', 'branch', 'payer', 'coverage_status', 'status')
    required_permissions_by_action = {
        'list': ('scheduling.view',),
        'retrieve': ('scheduling.view',),
        'create': ('admissions.manage',),
        'partial_update': ('admissions.manage',),
        'close': ('admissions.manage',),
        'cancel': ('admissions.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Admission.objects.none()
        return Admission.objects.select_related('patient', 'branch', 'payer', 'appointment').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        admission = serializer.save(tenant=self.request.tenant_context.tenant)
        if (
            admission.appointment_id
            and admission.appointment.status == Appointment.Status.SCHEDULED
        ):
            admission.appointment.status = Appointment.Status.ATTENDED
            admission.appointment.save(update_fields=['status', 'updated_at'])

        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='admission.create',
            target_type='admission',
            target_id=admission.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={
                'patient_id': str(admission.patient_id),
                'coverage_status': admission.coverage_status,
                'has_appointment': admission.appointment_id is not None,
            },
            request=self.request,
        )

    @extend_schema(
        tags=['Scheduling'],
        summary='Cerrar una admisión abierta',
        request=None,
        responses={200: AdmissionSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='close')
    def close(self, request, pk=None):
        admission = self.get_object()
        if admission.status != Admission.Status.OPEN:
            return Response(
                {'detail': 'Solo pueden cerrarse admisiones en estado open.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        admission.status = Admission.Status.CLOSED
        admission.save(update_fields=['status', 'updated_at'])
        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='admission.close',
            target_type='admission',
            target_id=admission.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            request=request,
        )
        return Response(self.get_serializer(admission).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['Scheduling'],
        summary='Cancelar una admisión abierta',
        request=None,
        responses={200: AdmissionSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        admission = self.get_object()
        if admission.status != Admission.Status.OPEN:
            return Response(
                {'detail': 'Solo pueden cancelarse admisiones en estado open.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        admission.status = Admission.Status.CANCELLED
        admission.save(update_fields=['status', 'updated_at'])
        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='admission.cancel',
            target_type='admission',
            target_id=admission.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            request=request,
        )
        return Response(self.get_serializer(admission).data, status=status.HTTP_200_OK)
