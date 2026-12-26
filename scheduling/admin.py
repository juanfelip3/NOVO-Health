from django.contrib import admin

from .models import Admission, Appointment, ScheduleBlock


@admin.register(ScheduleBlock)
class ScheduleBlockAdmin(admin.ModelAdmin):
    list_display = ('practitioner', 'service', 'kind', 'starts_at', 'ends_at', 'status', 'tenant')
    list_filter = ('kind', 'status', 'tenant')


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ('patient', 'practitioner', 'service', 'starts_at', 'ends_at', 'status', 'tenant')
    list_filter = ('status', 'tenant')


@admin.register(Admission)
class AdmissionAdmin(admin.ModelAdmin):
    list_display = ('patient', 'branch', 'payer', 'coverage_status', 'status', 'admitted_at', 'tenant')
    list_filter = ('coverage_status', 'status', 'tenant')
