from django.db.models import Q
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer
from audit.models import AuditEvent
from audit.services import record_audit_event

from .models import (
    Affiliation,
    Patient,
    PatientAuthorization,
    PatientIdentifier,
    PatientIdentityCase,
    Payer,
    normalize_identifier_value,
)
from .serializers import (
    AffiliationSerializer,
    PatientAuthorizationSerializer,
    PatientDuplicateResponseSerializer,
    PatientIdentifierSerializer,
    PatientIdentityCaseSerializer,
    PatientSerializer,
    PatientSummaryResponseSerializer,
    PayerSerializer,
    ResolveIdentityCaseSerializer,
)
from .services import register_patient


@extend_schema_view(
    list=extend_schema(tags=['Patients'], summary='Listar pagadores/EPS de la institución'),
    retrieve=extend_schema(tags=['Patients'], summary='Consultar detalle de un pagador'),
    create=extend_schema(tags=['Patients'], summary='Registrar pagador/EPS'),
    partial_update=extend_schema(tags=['Patients'], summary='Actualizar pagador/EPS'),
)
class PayerViewSet(viewsets.ModelViewSet):
    serializer_class = PayerSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('active', 'payer_code')
    required_permissions_by_action = {
        'list': ('patients.view',),
        'retrieve': ('patients.view',),
        'create': ('patients.manage',),
        'partial_update': ('patients.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Payer.objects.none()
        return Payer.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        payer = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='payer.create',
            target_type='payer',
            target_id=payer.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'payer_code': payer.payer_code},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(
        tags=['Patients'],
        summary='Buscar y listar pacientes de la institución activa',
        parameters=[
            OpenApiParameter('search', str, description='Buscar por nombre, apellido o número de documento'),
        ],
    ),
    retrieve=extend_schema(tags=['Patients'], summary='Consultar identidad de un paciente'),
    create=extend_schema(
        tags=['Patients'],
        summary='Registrar paciente con normalización y detección de duplicados sin fusión automática',
        responses={201: PatientSerializer, 409: PatientDuplicateResponseSerializer},
    ),
    partial_update=extend_schema(tags=['Patients'], summary='Actualizar datos demográficos del paciente'),
)
class PatientViewSet(viewsets.ModelViewSet):
    serializer_class = PatientSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('status', 'municipality_code')
    required_permissions_by_action = {
        'list': ('patients.view',),
        'retrieve': ('patients.view',),
        'create': ('patients.manage',),
        'partial_update': ('patients.manage',),
        'summary': ('patients.view',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Patient.objects.none()
        qs = Patient.objects.prefetch_related('identifiers').filter(
            tenant=self.request.tenant_context.tenant
        )
        search = self.request.query_params.get('search')
        if search:
            term = search.strip()
            normalized = normalize_identifier_value(term)
            qs = qs.filter(
                Q(given_names__icontains=term)
                | Q(family_names__icontains=term)
                | Q(identifiers__id_value__icontains=normalized)
            ).distinct()
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = dict(serializer.validated_data)
        id_type = data.pop('id_type', '')
        id_value = data.pop('id_value', '')
        issuer = data.pop('issuer', 'CO')
        data.pop('status', None)

        result = register_patient(
            tenant=request.tenant_context.tenant,
            actor_membership=request.tenant_context.membership,
            patient_data=data,
            id_type=id_type,
            id_value=id_value,
            issuer=issuer,
            request=request,
        )
        if result.duplicate_case is not None:
            return Response(
                {
                    'detail': (
                        'Se detectó un identificador vigente duplicado. '
                        'Se abrió caso de revisión manual sin fusión automática.'
                    ),
                    'identity_case_id': str(result.duplicate_case.id),
                    'candidate_patient_id': str(result.patient.id),
                },
                status=status.HTTP_409_CONFLICT,
            )

        out = self.get_serializer(result.patient)
        return Response(out.data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        patient = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='patient.update',
            target_type='patient',
            target_id=patient.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'status': patient.status},
            request=self.request,
        )

    @extend_schema(
        tags=['Patients'],
        summary='Consultar resumen integral de identidad, afiliaciones y autorizaciones del paciente',
        responses={200: PatientSummaryResponseSerializer},
    )
    @action(detail=True, methods=['get'], url_path='summary')
    def summary(self, request, pk=None):
        patient = self.get_object()
        affiliations = Affiliation.objects.select_related('payer').filter(
            tenant=request.tenant_context.tenant, patient=patient
        )
        authorizations = PatientAuthorization.objects.filter(
            tenant=request.tenant_context.tenant, patient=patient
        )
        return Response(
            {
                'patient': PatientSerializer(patient).data,
                'affiliations': AffiliationSerializer(affiliations, many=True).data,
                'authorizations': PatientAuthorizationSerializer(authorizations, many=True).data,
            }
        )


@extend_schema_view(
    list=extend_schema(tags=['Patients'], summary='Listar identificadores de pacientes'),
    retrieve=extend_schema(tags=['Patients'], summary='Consultar detalle de un identificador'),
    create=extend_schema(tags=['Patients'], summary='Registrar identificador adicional a un paciente'),
    partial_update=extend_schema(tags=['Patients'], summary='Actualizar vigencia o verificación de identificador'),
)
class PatientIdentifierViewSet(viewsets.ModelViewSet):
    serializer_class = PatientIdentifierSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('patient', 'id_type', 'verification_status')
    required_permissions_by_action = {
        'list': ('patients.view',),
        'retrieve': ('patients.view',),
        'create': ('patients.manage',),
        'partial_update': ('patients.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return PatientIdentifier.objects.none()
        return PatientIdentifier.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        identifier = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='patient_identifier.create',
            target_type='patient_identifier',
            target_id=identifier.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'patient_id': str(identifier.patient_id), 'id_type': identifier.id_type},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Patients'], summary='Listar casos de revisión de duplicidad e identidad'),
    retrieve=extend_schema(tags=['Patients'], summary='Consultar detalle de un caso de identidad'),
)
class PatientIdentityCaseViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PatientIdentityCaseSerializer
    permission_classes = [HasTenantPermission]
    filterset_fields = ('status', 'patient', 'candidate')
    required_permissions_by_action = {
        'list': ('patients.view',),
        'retrieve': ('patients.view',),
        'resolve': ('patients.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return PatientIdentityCase.objects.none()
        return PatientIdentityCase.objects.select_related(
            'patient', 'candidate', 'reviewed_by__user'
        ).filter(tenant=self.request.tenant_context.tenant)

    @extend_schema(
        tags=['Patients'],
        summary='Resolver manualmente un caso de posible duplicidad (distinct/linked/rejected)',
        request=ResolveIdentityCaseSerializer,
        responses={200: PatientIdentityCaseSerializer, 400: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='resolve')
    def resolve(self, request, pk=None):
        case = self.get_object()
        if case.status not in PatientIdentityCase.ACTIVE_STATUSES:
            return Response(
                {'detail': 'Este caso de identidad ya fue resuelto.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = ResolveIdentityCaseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        case.status = serializer.validated_data['status']
        case.decision_reason = serializer.validated_data['decision_reason']
        case.reviewed_by = request.tenant_context.membership
        case.reviewed_at = timezone.now()
        case.save()

        if case.status == PatientIdentityCase.Status.DISTINCT and case.candidate.status == Patient.Status.REVIEW:
            case.candidate.status = Patient.Status.ACTIVE
            case.candidate.save(update_fields=['status', 'updated_at'])

        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='patient_identity_case.resolve',
            target_type='patient_identity_case',
            target_id=case.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'resolution': case.status},
            request=request,
        )
        return Response(self.get_serializer(case).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(tags=['Patients'], summary='Listar afiliaciones de pacientes'),
    retrieve=extend_schema(tags=['Patients'], summary='Consultar detalle de afiliación'),
    create=extend_schema(tags=['Patients'], summary='Registrar afiliación a pagador/EPS'),
    partial_update=extend_schema(tags=['Patients'], summary='Actualizar afiliación'),
)
class AffiliationViewSet(viewsets.ModelViewSet):
    serializer_class = AffiliationSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('patient', 'payer', 'verification_status')
    required_permissions_by_action = {
        'list': ('patients.view',),
        'retrieve': ('patients.view',),
        'create': ('patients.manage',),
        'partial_update': ('patients.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Affiliation.objects.none()
        return Affiliation.objects.select_related('payer').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        affiliation = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='affiliation.create',
            target_type='affiliation',
            target_id=affiliation.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'patient_id': str(affiliation.patient_id)},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Patients'], summary='Listar autorizaciones y consentimientos de pacientes'),
    retrieve=extend_schema(tags=['Patients'], summary='Consultar detalle de autorización'),
    create=extend_schema(tags=['Patients'], summary='Registrar consentimiento o representación documentada'),
)
class PatientAuthorizationViewSet(viewsets.ModelViewSet):
    serializer_class = PatientAuthorizationSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('patient', 'purpose')
    required_permissions_by_action = {
        'list': ('patients.view',),
        'retrieve': ('patients.view',),
        'create': ('patients.manage',),
        'revoke': ('patients.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return PatientAuthorization.objects.none()
        return PatientAuthorization.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        auth = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='patient_authorization.create',
            target_type='patient_authorization',
            target_id=auth.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'patient_id': str(auth.patient_id), 'purpose': auth.purpose},
            request=self.request,
        )

    @extend_schema(
        tags=['Patients'],
        summary='Revocar autorización o representación del paciente',
        request=None,
        responses={200: PatientAuthorizationSerializer},
    )
    @action(detail=True, methods=['post'], url_path='revoke')
    def revoke(self, request, pk=None):
        auth = self.get_object()
        auth.revoke()
        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='patient_authorization.revoke',
            target_type='patient_authorization',
            target_id=auth.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'patient_id': str(auth.patient_id)},
            request=request,
        )
        return Response(self.get_serializer(auth).data, status=status.HTTP_200_OK)
