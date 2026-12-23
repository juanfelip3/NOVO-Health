from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ('occurred_at', 'tenant', 'action', 'outcome', 'target_type', 'actor')
    list_filter = ('outcome', 'action', 'target_type', 'tenant')
    search_fields = ('action', 'target_type', 'correlation_id')
    readonly_fields = (
        'id',
        'tenant',
        'actor',
        'action',
        'target_type',
        'target_id',
        'purpose',
        'outcome',
        'correlation_id',
        'occurred_at',
        'metadata',
        'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
