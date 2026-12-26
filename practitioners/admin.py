from django.contrib import admin

from .models import Practitioner, PractitionerService, Service


@admin.register(Practitioner)
class PractitionerAdmin(admin.ModelAdmin):
    list_display = ('display_name', 'tenant', 'id_type', 'id_number', 'specialty_code', 'status')
    list_filter = ('status', 'tenant', 'specialty_code')
    search_fields = ('display_name', 'id_number', 'registration_ref')
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ('name', 'service_code', 'branch', 'modality_code', 'active')
    list_filter = ('active', 'modality_code', 'tenant')
    search_fields = ('name', 'service_code', 'reps_service_ref')
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(PractitionerService)
class PractitionerServiceAdmin(admin.ModelAdmin):
    list_display = ('practitioner', 'service', 'valid_from', 'valid_to')
    list_filter = ('tenant', 'service')
    readonly_fields = ('id', 'created_at', 'updated_at')
