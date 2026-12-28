from django.contrib import admin

from .models import CatalogItem, CatalogRelease


@admin.register(CatalogRelease)
class CatalogReleaseAdmin(admin.ModelAdmin):
    list_display = ('catalog_key', 'version', 'status', 'valid_from', 'valid_to', 'created_at')
    list_filter = ('catalog_key', 'status')
    search_fields = ('catalog_key', 'version', 'sha256')
    readonly_fields = ('id', 'created_at')

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CatalogItem)
class CatalogItemAdmin(admin.ModelAdmin):
    list_display = ('code', 'label', 'release')
    list_filter = ('release__catalog_key', 'release__status')
    search_fields = ('code', 'label')
    readonly_fields = ('id', 'created_at')
