from django.utils import timezone
from rest_framework import serializers

from tenants.models import Branch
from tenants.serializers import BranchSerializer, TenantSummarySerializer

from .models import Membership, MembershipGrant, Role, User
from .permissions_catalog import validate_permission_list


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ('id', 'email', 'full_name', 'is_active', 'mfa_enabled', 'created_at')
        read_only_fields = fields


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class MfaCodeSerializer(serializers.Serializer):
    code = serializers.CharField(min_length=6, max_length=8)


class SwitchContextSerializer(serializers.Serializer):
    tenant_id = serializers.UUIDField()
    branch_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class DetailResponseSerializer(serializers.Serializer):
    detail = serializers.CharField()


class TenantContextResponseSerializer(serializers.Serializer):
    tenant = TenantSummarySerializer()
    branch = BranchSerializer(allow_null=True)
    membership_id = serializers.UUIDField()
    permissions = serializers.ListField(child=serializers.CharField())


class AuthSessionResponseSerializer(serializers.Serializer):
    mfa_required = serializers.BooleanField()
    detail = serializers.CharField(required=False)
    user = UserSerializer(required=False)
    context = TenantContextResponseSerializer(allow_null=True, required=False)


class MfaSetupResponseSerializer(serializers.Serializer):
    secret = serializers.CharField()
    otpauth_uri = serializers.CharField()


class UserMembershipSummarySerializer(serializers.Serializer):
    membership_id = serializers.UUIDField()
    tenant = TenantSummarySerializer()
    has_tenant_wide_access = serializers.BooleanField()
    branches = BranchSerializer(many=True)


class MeResponseSerializer(serializers.Serializer):
    user = UserSerializer()
    context = TenantContextResponseSerializer(allow_null=True)
    memberships = UserMembershipSummarySerializer(many=True)


class ContextSwitchResponseSerializer(serializers.Serializer):
    context = TenantContextResponseSerializer()


class PermissionItemSerializer(serializers.Serializer):
    key = serializers.CharField()
    description = serializers.CharField()


class PermissionCatalogResponseSerializer(serializers.Serializer):
    permissions = PermissionItemSerializer(many=True)


class RoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = ('id', 'name', 'permissions', 'active', 'created_at', 'updated_at')
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate_permissions(self, value):
        try:
            return validate_permission_list(value)
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_name(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('El nombre del rol es obligatorio.')
        request = self.context.get('request')
        tenant = getattr(getattr(request, 'tenant_context', None), 'tenant', None)
        if tenant is not None:
            qs = Role.objects.filter(tenant=tenant, name=cleaned)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError('Ya existe un rol con este nombre en la institución.')
        return cleaned


class MembershipSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_full_name = serializers.CharField(source='user.full_name', read_only=True)
    email = serializers.EmailField(write_only=True, required=False)

    class Meta:
        model = Membership
        fields = (
            'id',
            'user',
            'email',
            'user_email',
            'user_full_name',
            'status',
            'valid_until',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'user', 'user_email', 'user_full_name', 'created_at', 'updated_at')

    def validate(self, attrs):
        request = self.context['request']
        tenant = request.tenant_context.tenant

        if self.instance is None:
            email = attrs.pop('email', None)
            if not email:
                raise serializers.ValidationError({'email': 'El correo del usuario es obligatorio.'})
            normalized = User.objects.normalize_email(email)
            try:
                user = User.objects.get(email=normalized, is_active=True)
            except User.DoesNotExist as exc:
                raise serializers.ValidationError(
                    {'email': 'No existe un usuario activo con ese correo.'}
                ) from exc

            if Membership.objects.filter(tenant=tenant, user=user).exists():
                raise serializers.ValidationError(
                    {'email': 'El usuario ya posee una membresía en esta institución.'}
                )
            attrs['user'] = user
        else:
            attrs.pop('email', None)

        return attrs


class MembershipGrantSerializer(serializers.ModelSerializer):
    role_name = serializers.CharField(source='role.name', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True, default=None)
    user_email = serializers.EmailField(source='membership.user.email', read_only=True)

    class Meta:
        model = MembershipGrant
        fields = (
            'id',
            'membership',
            'user_email',
            'role',
            'role_name',
            'branch',
            'branch_name',
            'valid_from',
            'valid_until',
            'revoked_at',
            'granted_by',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'user_email',
            'role_name',
            'branch_name',
            'revoked_at',
            'granted_by',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        tenant = self.context['request'].tenant_context.tenant
        membership = attrs.get('membership')
        role = attrs.get('role')
        branch = attrs.get('branch')
        valid_from = attrs.get('valid_from') or timezone.now()
        valid_until = attrs.get('valid_until')

        if membership is not None and membership.tenant_id != tenant.id:
            raise serializers.ValidationError({'membership': 'Membresía no válida en esta institución.'})
        if role is not None and role.tenant_id != tenant.id:
            raise serializers.ValidationError({'role': 'Rol no válido en esta institución.'})
        if branch is not None and branch.tenant_id != tenant.id:
            raise serializers.ValidationError({'branch': 'Sede no válida en esta institución.'})
        if valid_until is not None and valid_until <= valid_from:
            raise serializers.ValidationError(
                {'valid_until': 'La fecha de fin debe ser posterior a la fecha de inicio.'}
            )

        if membership is not None and role is not None:
            duplicate_qs = MembershipGrant.objects.filter(
                tenant=tenant,
                membership=membership,
                role=role,
                revoked_at__isnull=True,
            )
            if branch is None:
                duplicate_qs = duplicate_qs.filter(branch__isnull=True)
            else:
                duplicate_qs = duplicate_qs.filter(branch=branch)
            if duplicate_qs.exists():
                raise serializers.ValidationError(
                    'Ya existe un grant activo equivalente para esta membresía, rol y alcance.'
                )

        return attrs


def serialize_tenant_context(context) -> dict | None:
    if context is None:
        return None
    return {
        'tenant': TenantSummarySerializer(context.tenant).data,
        'branch': BranchSerializer(context.branch).data if context.branch else None,
        'membership_id': str(context.membership.id),
        'permissions': sorted(context.permissions),
    }


def serialize_user_memberships(user: User, active_memberships, get_grants_fn) -> list[dict]:
    items = []
    for membership in active_memberships:
        grants = list(get_grants_fn(membership))
        has_tenant_wide = any(g.branch_id is None for g in grants)
        if has_tenant_wide:
            branches = list(
                Branch.objects.filter(
                    tenant_id=membership.tenant_id,
                    status=Branch.Status.ACTIVE,
                )
            )
        else:
            branch_ids = {g.branch_id for g in grants if g.branch_id is not None}
            branches = list(
                Branch.objects.filter(
                    tenant_id=membership.tenant_id,
                    id__in=branch_ids,
                    status=Branch.Status.ACTIVE,
                )
            )

        items.append(
            {
                'membership_id': str(membership.id),
                'tenant': TenantSummarySerializer(membership.tenant).data,
                'has_tenant_wide_access': has_tenant_wide,
                'branches': BranchSerializer(branches, many=True).data,
            }
        )
    return items
