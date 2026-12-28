from django.contrib import admin

from .models import Branch, Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ('legal_name', 'tax_id', 'status', 'timezone', 'created_at')
    list_filter = ('status',)
    search_fields = ('legal_name', 'tax_id')
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ('name', 'tenant', 'reps_code', 'municipality_code', 'status')
    list_filter = ('status', 'tenant')
    search_fields = ('name', 'reps_code', 'municipality_code')
    readonly_fields = ('id', 'created_at', 'updated_at')
