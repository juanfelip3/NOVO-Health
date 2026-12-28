from django.conf import settings
from rest_framework.permissions import BasePermission

from audit.models import AuditEvent
from audit.services import record_audit_event
from tenants.rls import set_rls_tenant

from .services import SESSION_MFA_VERIFIED_KEY, resolve_request_context


class IsFullyAuthenticated(BasePermission):
    """Exige usuario autenticado y verificación MFA completada cuando MFA está activo."""

    message = 'Autenticación completa requerida.'

    def has_permission(self, request, view) -> bool:
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated or not user.is_active:
            return False
        return not (
            getattr(settings, 'MFA_ENABLED', True)
            and user.mfa_enabled
            and not request.session.get(SESSION_MFA_VERIFIED_KEY, False)
        )


class HasTenantPermission(IsFullyAuthenticated):
    """Evalúa contexto institucional vigente y permisos granulares por acción o método.

    Los ViewSets pueden definir `required_permissions_by_action` (dict acción DRF -> tupla
    de permisos), `required_permissions_by_method` o `required_permissions`.
    """

    message = 'No tiene permisos vigentes en el contexto institucional actual.'

    def _get_required_permissions(self, request, view) -> tuple[str, ...]:
        by_action = getattr(view, 'required_permissions_by_action', None)
        action = getattr(view, 'action', None)
        if isinstance(by_action, dict) and action is not None:
            return tuple(by_action.get(action, ()))

        by_method = getattr(view, 'required_permissions_by_method', None)
        if isinstance(by_method, dict):
            return tuple(by_method.get(request.method, ()))

        perms = getattr(view, 'required_permissions', ())
        return tuple(perms)

    def has_permission(self, request, view) -> bool:
        if not super().has_permission(request, view):
            return False

        context = resolve_request_context(request)
        if context is None:
            return False

        request.tenant_context = context
        set_rls_tenant(context.tenant.id, local=False)
        required = self._get_required_permissions(request, view)
        if not required:
            return True

        allowed = context.has_permissions(required)
        if not allowed:
            record_audit_event(
                tenant=context.tenant,
                actor=context.membership,
                action='access.denied',
                target_type=view.__class__.__name__,
                outcome=AuditEvent.Outcome.DENIED,
                metadata={
                    'path': request.path,
                    'method': request.method,
                    'required_permissions': list(required),
                },
                request=request,
            )
        return allowed
