from .rls import clear_rls_tenant


class TenantRlsCleanupMiddleware:
    """Garantiza que ninguna conexión reutilizada conserve app.current_tenant_id entre requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        clear_rls_tenant(local=False)
        try:
            return self.get_response(request)
        finally:
            clear_rls_tenant(local=False)
