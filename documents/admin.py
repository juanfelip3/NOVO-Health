from django.contrib import admin

from .models import Document


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = (
        'original_filename',
        'tenant',
        'classification',
        'media_type',
        'size_bytes',
        'legal_hold',
        'created_at',
    )
    list_filter = ('classification', 'legal_hold', 'tenant')
    search_fields = ('original_filename', 'sha256')
    readonly_fields = (
        'id',
        'tenant',
        'storage_key',
        'original_filename',
        'media_type',
        'size_bytes',
        'sha256',
        'classification',
        'previous_version',
        'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
