from dataclasses import dataclass
from uuid import UUID

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from tenants.models import Branch, Tenant

from .models import Membership, MembershipGrant, User

SESSION_TENANT_KEY = 'active_tenant_id'
SESSION_BRANCH_KEY = 'active_branch_id'
SESSION_MFA_VERIFIED_KEY = 'mfa_verified'
SESSION_MFA_PENDING_USER_KEY = 'mfa_pending_user_id'
SESSION_MFA_PENDING_EXP_KEY = 'mfa_pending_expires_at'
SESSION_MFA_SETUP_KEY = 'mfa_setup_payload'


@dataclass(frozen=True)
class TenantContext:
    tenant: Tenant
    membership: Membership
    branch: Branch | None
    permissions: frozenset[str]
    grants: tuple[MembershipGrant, ...]

    def has_permission(self, perm: str) -> bool:
        return perm in self.permissions

    def has_permissions(self, perms: tuple[str, ...] | list[str]) -> bool:
        return all(p in self.permissions for p in perms)


def get_effective_grants_queryset(membership: Membership, at=None):
    now = at or timezone.now()
    return (
        MembershipGrant.objects.select_related('role', 'branch', 'tenant', 'membership')
        .filter(
            tenant_id=membership.tenant_id,
            membership_id=membership.id,
            revoked_at__isnull=True,
            role__active=True,
            valid_from__lte=now,
        )
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gt=now))
        .filter(Q(branch__isnull=True) | Q(branch__status=Branch.Status.ACTIVE))
    )


def get_active_memberships_for_user(user: User, at=None) -> list[Membership]:
    if not user or not user.is_authenticated or not user.is_active:
        return []
    now = at or timezone.now()
    qs = (
        Membership.objects.select_related('tenant', 'user')
        .filter(
            user_id=user.id,
            status=Membership.Status.ACTIVE,
            tenant__status=Tenant.Status.ACTIVE,
        )
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gt=now))
    )
    return list(qs)


def resolve_context_for_user(
    user: User,
    tenant_id: UUID | str | None,
    branch_id: UUID | str | None = None,
    at=None,
) -> TenantContext | None:
    if not user or not user.is_authenticated or not user.is_active or not tenant_id:
        return None

    now = at or timezone.now()
    try:
        membership = (
            Membership.objects.select_related('tenant', 'user')
            .filter(
                user_id=user.id,
                tenant_id=tenant_id,
                status=Membership.Status.ACTIVE,
                tenant__status=Tenant.Status.ACTIVE,
            )
            .filter(Q(valid_until__isnull=True) | Q(valid_until__gt=now))
            .get()
        )
    except (Membership.DoesNotExist, ValueError):
        return None

    grants_qs = get_effective_grants_queryset(membership, at=now)

    branch = None
    if branch_id is not None:
        try:
            branch = Branch.objects.get(
                id=branch_id,
                tenant_id=membership.tenant_id,
                status=Branch.Status.ACTIVE,
            )
        except (Branch.DoesNotExist, ValueError):
            return None
        scoped_grants = list(
            grants_qs.filter(Q(branch__isnull=True) | Q(branch_id=branch.id))
        )
    else:
        scoped_grants = list(grants_qs.filter(branch__isnull=True))

    if not scoped_grants:
        return None

    permissions: set[str] = set()
    for grant in scoped_grants:
        permissions.update(grant.role.permissions)

    return TenantContext(
        tenant=membership.tenant,
        membership=membership,
        branch=branch,
        permissions=frozenset(permissions),
        grants=tuple(scoped_grants),
    )


def resolve_request_context(request) -> TenantContext | None:
    cached = getattr(request, '_tenant_context', None)
    if cached is not None:
        return cached

    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return None

    if (
        getattr(settings, 'MFA_ENABLED', True)
        and user.mfa_enabled
        and not request.session.get(SESSION_MFA_VERIFIED_KEY, False)
    ):
        return None

    tenant_id = request.session.get(SESSION_TENANT_KEY)
    branch_id = request.session.get(SESSION_BRANCH_KEY)
    context = resolve_context_for_user(user, tenant_id=tenant_id, branch_id=branch_id)
    request._tenant_context = context
    return context


def select_default_context_for_session(request, user: User) -> TenantContext | None:
    """Inicializa contexto solo si el usuario tiene exactamente una membresía activa y un único alcance obvio."""
    memberships = get_active_memberships_for_user(user)
    if len(memberships) != 1:
        clear_session_context(request)
        return None

    membership = memberships[0]
    grants = list(get_effective_grants_queryset(membership))
    if not grants:
        clear_session_context(request)
        return None

    has_tenant_wide = any(g.branch_id is None for g in grants)
    branch_ids = {g.branch_id for g in grants if g.branch_id is not None}

    branch_id = None
    if not has_tenant_wide:
        if len(branch_ids) != 1:
            clear_session_context(request)
            return None
        branch_id = next(iter(branch_ids))

    context = resolve_context_for_user(user, tenant_id=membership.tenant_id, branch_id=branch_id)
    if context is None:
        clear_session_context(request)
        return None

    set_session_context(request, context)
    return context


def set_session_context(request, context: TenantContext) -> None:
    request.session[SESSION_TENANT_KEY] = str(context.tenant.id)
    request.session[SESSION_BRANCH_KEY] = str(context.branch.id) if context.branch else None
    request._tenant_context = context


def clear_session_context(request) -> None:
    request.session.pop(SESSION_TENANT_KEY, None)
    request.session.pop(SESSION_BRANCH_KEY, None)
    request._tenant_context = None
