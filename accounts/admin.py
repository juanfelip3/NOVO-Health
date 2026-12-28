from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Membership, MembershipGrant, Role, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ('email',)
    list_display = ('email', 'full_name', 'is_active', 'is_staff', 'mfa_enabled', 'created_at')
    list_filter = ('is_active', 'is_staff', 'is_superuser', 'mfa_enabled')
    search_fields = ('email', 'full_name')
    readonly_fields = ('id', 'last_login', 'mfa_confirmed_at', 'created_at', 'updated_at')
    exclude = ('mfa_secret_encrypted',)

    fieldsets = (
        (None, {'fields': ('id', 'email', 'password')}),
        ('Información', {'fields': ('full_name',)}),
        (
            'Seguridad y acceso técnico',
            {
                'fields': (
                    'is_active',
                    'is_staff',
                    'is_superuser',
                    'mfa_enabled',
                    'mfa_confirmed_at',
                )
            },
        ),
        ('Fechas', {'fields': ('last_login', 'created_at', 'updated_at')}),
    )

    add_fieldsets = (
        (
            None,
            {
                'classes': ('wide',),
                'fields': ('email', 'full_name', 'password1', 'password2', 'is_active', 'is_staff'),
            },
        ),
    )


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ('name', 'tenant', 'active', 'created_at')
    list_filter = ('active', 'tenant')
    search_fields = ('name',)
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'tenant', 'status', 'valid_until', 'created_at')
    list_filter = ('status', 'tenant')
    search_fields = ('user__email', 'tenant__legal_name')
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(MembershipGrant)
class MembershipGrantAdmin(admin.ModelAdmin):
    list_display = ('membership', 'role', 'branch', 'tenant', 'valid_from', 'valid_until', 'revoked_at')
    list_filter = ('tenant', 'role')
    readonly_fields = ('id', 'created_at', 'updated_at')
