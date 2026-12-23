import time

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from django_ratelimit.core import is_ratelimited
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from audit.models import AuditEvent
from audit.services import record_audit_event

from .mfa import (
    build_provisioning_uri,
    decrypt_secret,
    encrypt_secret,
    generate_totp_secret,
    verify_totp_code,
)
from .models import Membership, MembershipGrant, Role, User
from .permissions import HasTenantPermission, IsFullyAuthenticated
from .permissions_catalog import PERMISSIONS
from .serializers import (
    AuthSessionResponseSerializer,
    ContextSwitchResponseSerializer,
    DetailResponseSerializer,
    LoginSerializer,
    MembershipGrantSerializer,
    MembershipSerializer,
    MeResponseSerializer,
    MfaCodeSerializer,
    MfaSetupResponseSerializer,
    PermissionCatalogResponseSerializer,
    RoleSerializer,
    SwitchContextSerializer,
    UserSerializer,
    serialize_tenant_context,
    serialize_user_memberships,
)
from .services import (
    SESSION_MFA_PENDING_EXP_KEY,
    SESSION_MFA_PENDING_USER_KEY,
    SESSION_MFA_SETUP_KEY,
    SESSION_MFA_VERIFIED_KEY,
    clear_session_context,
    get_active_memberships_for_user,
    get_effective_grants_queryset,
    resolve_context_for_user,
    resolve_request_context,
    select_default_context_for_session,
    set_session_context,
)

MFA_PENDING_WINDOW_SECONDS = 300


class AuthViewSet(viewsets.ViewSet):
    """Acciones de sesión, CSRF, contexto institucional y catálogo de permisos."""

    @extend_schema(
        tags=['Auth'],
        summary='Obtener cookie CSRF para sesiones web',
        responses={200: DetailResponseSerializer},
    )
    @method_decorator(ensure_csrf_cookie)
    @action(detail=False, methods=['get'], url_path='csrf', permission_classes=[AllowAny])
    def csrf(self, request):
        return Response({'detail': 'CSRF cookie configurada.'})

    @extend_schema(
        tags=['Auth'],
        summary='Iniciar sesión con correo y contraseña',
        request=LoginSerializer,
        responses={
            200: AuthSessionResponseSerializer,
            401: DetailResponseSerializer,
            429: DetailResponseSerializer,
        },
    )
    @action(detail=False, methods=['post'], url_path='login', permission_classes=[AllowAny])
    def login(self, request):
        if is_ratelimited(
            request._request,
            group='auth_login',
            key='ip',
            rate='10/m',
            method='POST',
            increment=True,
        ):
            return Response(
                {'detail': 'Demasiados intentos de inicio de sesión. Intente más tarde.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = User.objects.normalize_email(serializer.validated_data['email'])
        password = serializer.validated_data['password']
        user = authenticate(request, username=email, password=password)

        if user is None or not user.is_active:
            return Response(
                {'detail': 'Credenciales inválidas.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if getattr(settings, 'MFA_ENABLED', True) and user.mfa_enabled:
            request.session.flush()
            request.session[SESSION_MFA_PENDING_USER_KEY] = str(user.id)
            request.session[SESSION_MFA_PENDING_EXP_KEY] = (
                int(time.time()) + MFA_PENDING_WINDOW_SECONDS
            )
            return Response(
                {
                    'mfa_required': True,
                    'detail': 'Verificación MFA requerida para completar el acceso.',
                },
                status=status.HTTP_200_OK,
            )

        login(request, user)
        request.session.pop(SESSION_MFA_PENDING_USER_KEY, None)
        request.session.pop(SESSION_MFA_PENDING_EXP_KEY, None)
        request.session[SESSION_MFA_VERIFIED_KEY] = False
        context = select_default_context_for_session(request, user)
        if context is not None:
            record_audit_event(
                tenant=context.tenant,
                actor=context.membership,
                action='auth.login',
                target_type='user',
                target_id=user.id,
                outcome=AuditEvent.Outcome.ALLOWED,
                metadata={'mfa': False},
                request=request,
            )

        return Response(
            {
                'mfa_required': False,
                'user': UserSerializer(user).data,
                'context': serialize_tenant_context(context),
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=['Auth'],
        summary='Cerrar sesión actual',
        request=None,
        responses={204: None},
    )
    @action(detail=False, methods=['post'], url_path='logout', permission_classes=[IsAuthenticated])
    def logout(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=['Auth'],
        summary='Consultar usuario autenticado, contexto activo y membresías',
        responses={200: MeResponseSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='me',
        permission_classes=[IsFullyAuthenticated],
    )
    def me(self, request):
        context = resolve_request_context(request)
        if context is None:
            clear_session_context(request)

        memberships = get_active_memberships_for_user(request.user)
        return Response(
            {
                'user': UserSerializer(request.user).data,
                'context': serialize_tenant_context(context),
                'memberships': serialize_user_memberships(
                    request.user,
                    memberships,
                    get_effective_grants_queryset,
                ),
            }
        )

    @extend_schema(
        tags=['Auth'],
        summary='Cambiar institución o sede activa de la sesión',
        request=SwitchContextSerializer,
        responses={
            200: ContextSwitchResponseSerializer,
            403: DetailResponseSerializer,
        },
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='context',
        permission_classes=[IsFullyAuthenticated],
    )
    def switch_context(self, request):
        serializer = SwitchContextSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        context = resolve_context_for_user(
            request.user,
            tenant_id=serializer.validated_data['tenant_id'],
            branch_id=serializer.validated_data.get('branch_id'),
        )
        if context is None:
            return Response(
                {'detail': 'No tiene acceso vigente al contexto solicitado.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        set_session_context(request, context)
        record_audit_event(
            tenant=context.tenant,
            actor=context.membership,
            action='auth.context.switch',
            target_type='branch' if context.branch else 'tenant',
            target_id=context.branch.id if context.branch else context.tenant.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'branch_id': str(context.branch.id) if context.branch else None},
            request=request,
        )
        return Response(
            {'context': serialize_tenant_context(context)},
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=['Auth'],
        summary='Listar catálogo oficial de claves de permisos',
        responses={200: PermissionCatalogResponseSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='permissions',
        permission_classes=[IsFullyAuthenticated],
    )
    def permissions_catalog(self, request):
        return Response(
            {
                'permissions': [
                    {'key': key, 'description': description}
                    for key, description in sorted(PERMISSIONS.items())
                ]
            }
        )


class MfaViewSet(viewsets.ViewSet):
    """Acciones de enrolamiento y verificación MFA TOTP."""

    @extend_schema(
        tags=['MFA'],
        summary='Iniciar configuración de MFA TOTP',
        request=None,
        responses={
            200: MfaSetupResponseSerializer,
            400: DetailResponseSerializer,
        },
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='setup',
        permission_classes=[IsFullyAuthenticated],
    )
    def setup(self, request):
        if not getattr(settings, 'MFA_ENABLED', True):
            return Response(
                {'detail': 'MFA se encuentra desactivado en este entorno.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if request.user.mfa_enabled:
            return Response(
                {'detail': 'MFA ya se encuentra habilitado para esta cuenta.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        secret = generate_totp_secret()
        request.session[SESSION_MFA_SETUP_KEY] = encrypt_secret(secret)

        return Response(
            {
                'secret': secret,
                'otpauth_uri': build_provisioning_uri(secret, request.user.email),
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=['MFA'],
        summary='Confirmar enrolamiento MFA con primer código TOTP',
        request=MfaCodeSerializer,
        responses={
            200: DetailResponseSerializer,
            400: DetailResponseSerializer,
            429: DetailResponseSerializer,
        },
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='confirm',
        permission_classes=[IsFullyAuthenticated],
    )
    def confirm(self, request):
        if not getattr(settings, 'MFA_ENABLED', True):
            return Response(
                {'detail': 'MFA se encuentra desactivado en este entorno.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if is_ratelimited(
            request._request,
            group='auth_mfa_confirm',
            key='user_or_ip',
            rate='10/m',
            method='POST',
            increment=True,
        ):
            return Response(
                {'detail': 'Demasiados intentos de confirmación MFA.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        if request.user.mfa_enabled:
            return Response(
                {'detail': 'MFA ya se encuentra habilitado.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        encrypted = request.session.get(SESSION_MFA_SETUP_KEY)
        if not encrypted:
            return Response(
                {'detail': 'Debe iniciar la configuración de MFA antes de confirmar.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = MfaCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            secret = decrypt_secret(encrypted)
        except ValueError:
            request.session.pop(SESSION_MFA_SETUP_KEY, None)
            return Response(
                {'detail': 'Configuración MFA inválida. Inicie nuevamente.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not verify_totp_code(
            user_id=str(request.user.id),
            secret=secret,
            code=serializer.validated_data['code'],
        ):
            return Response(
                {'detail': 'Código MFA inválido.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        request.user.mfa_secret_encrypted = encrypted
        request.user.mfa_enabled = True
        request.user.mfa_confirmed_at = timezone.now()
        request.user.save(
            update_fields=[
                'mfa_secret_encrypted',
                'mfa_enabled',
                'mfa_confirmed_at',
                'updated_at',
            ]
        )

        request.session.pop(SESSION_MFA_SETUP_KEY, None)
        request.session[SESSION_MFA_VERIFIED_KEY] = True

        return Response({'detail': 'MFA habilitado correctamente.'}, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['MFA'],
        summary='Verificar código TOTP para completar inicio de sesión',
        request=MfaCodeSerializer,
        responses={
            200: AuthSessionResponseSerializer,
            400: DetailResponseSerializer,
            401: DetailResponseSerializer,
            429: DetailResponseSerializer,
        },
    )
    @action(detail=False, methods=['post'], url_path='verify', permission_classes=[AllowAny])
    def verify(self, request):
        if not getattr(settings, 'MFA_ENABLED', True):
            return Response(
                {'detail': 'MFA se encuentra desactivado en este entorno.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if is_ratelimited(
            request._request,
            group='auth_mfa_verify',
            key='ip',
            rate='10/m',
            method='POST',
            increment=True,
        ):
            return Response(
                {'detail': 'Demasiados intentos de verificación MFA. Intente más tarde.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        pending_user_id = request.session.get(SESSION_MFA_PENDING_USER_KEY)
        pending_exp = request.session.get(SESSION_MFA_PENDING_EXP_KEY, 0)
        if not pending_user_id or int(time.time()) > int(pending_exp):
            request.session.pop(SESSION_MFA_PENDING_USER_KEY, None)
            request.session.pop(SESSION_MFA_PENDING_EXP_KEY, None)
            return Response(
                {'detail': 'Sesión MFA expirada o inválida.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        serializer = MfaCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            user = User.objects.get(id=pending_user_id, is_active=True, mfa_enabled=True)
            secret = decrypt_secret(user.mfa_secret_encrypted)
        except (User.DoesNotExist, ValueError):
            request.session.flush()
            return Response(
                {'detail': 'Sesión MFA inválida.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not verify_totp_code(
            user_id=str(user.id),
            secret=secret,
            code=serializer.validated_data['code'],
        ):
            return Response(
                {'detail': 'Código MFA inválido.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        login(request, user)
        request.session.pop(SESSION_MFA_PENDING_USER_KEY, None)
        request.session.pop(SESSION_MFA_PENDING_EXP_KEY, None)
        request.session[SESSION_MFA_VERIFIED_KEY] = True
        context = select_default_context_for_session(request, user)
        if context is not None:
            record_audit_event(
                tenant=context.tenant,
                actor=context.membership,
                action='auth.login',
                target_type='user',
                target_id=user.id,
                outcome=AuditEvent.Outcome.ALLOWED,
                metadata={'mfa': True},
                request=request,
            )

        return Response(
            {
                'mfa_required': False,
                'user': UserSerializer(user).data,
                'context': serialize_tenant_context(context),
            },
            status=status.HTTP_200_OK,
        )


@extend_schema_view(
    list=extend_schema(tags=['Roles'], summary='Listar roles de la institución activa'),
    retrieve=extend_schema(tags=['Roles'], summary='Consultar detalle de un rol'),
    create=extend_schema(tags=['Roles'], summary='Crear rol institucional'),
    partial_update=extend_schema(tags=['Roles'], summary='Actualizar permisos o estado de un rol'),
)
class RoleViewSet(viewsets.ModelViewSet):
    serializer_class = RoleSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    required_permissions_by_action = {
        'list': ('core.role.view',),
        'retrieve': ('core.role.view',),
        'create': ('core.role.manage',),
        'partial_update': ('core.role.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Role.objects.none()
        return Role.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        role = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='role.create',
            target_type='role',
            target_id=role.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'name': role.name, 'permissions_count': len(role.permissions)},
            request=self.request,
        )

    def perform_update(self, serializer):
        role = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='role.update',
            target_type='role',
            target_id=role.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'active': role.active, 'permissions_count': len(role.permissions)},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Memberships'], summary='Listar membresías de la institución activa'),
    retrieve=extend_schema(tags=['Memberships'], summary='Consultar detalle de una membresía'),
    create=extend_schema(
        tags=['Memberships'], summary='Asociar usuario existente a la institución'
    ),
    partial_update=extend_schema(
        tags=['Memberships'], summary='Actualizar estado o vigencia de membresía'
    ),
)
class MembershipViewSet(viewsets.ModelViewSet):
    serializer_class = MembershipSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    required_permissions_by_action = {
        'list': ('core.membership.view',),
        'retrieve': ('core.membership.view',),
        'create': ('core.membership.manage',),
        'partial_update': ('core.membership.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Membership.objects.none()
        return Membership.objects.select_related('user').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        membership = serializer.save(tenant=self.request.tenant_context.tenant)
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='membership.create',
            target_type='membership',
            target_id=membership.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'status': membership.status},
            request=self.request,
        )

    def perform_update(self, serializer):
        membership = serializer.save()
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='membership.update',
            target_type='membership',
            target_id=membership.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'status': membership.status},
            request=self.request,
        )


@extend_schema_view(
    list=extend_schema(tags=['Grants'], summary='Listar asignaciones de roles y alcances'),
    retrieve=extend_schema(tags=['Grants'], summary='Consultar detalle de una asignación'),
    create=extend_schema(
        tags=['Grants'], summary='Asignar rol a membresía por sede o institución'
    ),
)
class MembershipGrantViewSet(viewsets.ModelViewSet):
    serializer_class = MembershipGrantSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    required_permissions_by_action = {
        'list': ('core.grant.view',),
        'retrieve': ('core.grant.view',),
        'create': ('core.grant.manage',),
        'revoke': ('core.grant.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return MembershipGrant.objects.none()
        return MembershipGrant.objects.select_related(
            'membership__user', 'role', 'branch', 'granted_by'
        ).filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        grant = serializer.save(
            tenant=self.request.tenant_context.tenant,
            granted_by=self.request.tenant_context.membership,
        )
        record_audit_event(
            tenant=self.request.tenant_context.tenant,
            actor=self.request.tenant_context.membership,
            action='grant.create',
            target_type='membership_grant',
            target_id=grant.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={
                'membership_id': str(grant.membership_id),
                'role_id': str(grant.role_id),
                'branch_id': str(grant.branch_id) if grant.branch_id else None,
            },
            request=self.request,
        )

    @extend_schema(
        tags=['Grants'],
        summary='Revocar una asignación de rol',
        request=None,
        responses={
            200: MembershipGrantSerializer,
            404: DetailResponseSerializer,
        },
    )
    @action(detail=True, methods=['post'], url_path='revoke')
    def revoke(self, request, pk=None):
        grant = self.get_object()
        grant.revoke()
        record_audit_event(
            tenant=request.tenant_context.tenant,
            actor=request.tenant_context.membership,
            action='grant.revoke',
            target_type='membership_grant',
            target_id=grant.id,
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={'membership_id': str(grant.membership_id)},
            request=request,
        )
        return Response(self.get_serializer(grant).data, status=status.HTTP_200_OK)
