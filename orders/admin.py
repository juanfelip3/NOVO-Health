from django.contrib import admin

from .models import (
    Authorization,
    Dispensation,
    ExternalIdentifier,
    MedicalOrder,
    OrderItem,
    ServiceDelivery,
    SourceSystem,
)


@admin.register(MedicalOrder)
class MedicalOrderAdmin(admin.ModelAdmin):
    list_display = ('id', 'encounter', 'author', 'status', 'issued_at', 'previous_order')
    list_filter = ('status',)


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ('order', 'kind', 'code', 'quantity', 'unit_code', 'status')
    list_filter = ('kind', 'status')


@admin.register(Authorization)
class AuthorizationAdmin(admin.ModelAdmin):
    list_display = ('order_item', 'payer', 'reference', 'status', 'valid_from', 'valid_to')
    list_filter = ('status',)


@admin.register(SourceSystem)
class SourceSystemAdmin(admin.ModelAdmin):
    list_display = ('name', 'source_type', 'external_namespace', 'active', 'tenant')
    list_filter = ('source_type', 'active')


@admin.register(ExternalIdentifier)
class ExternalIdentifierAdmin(admin.ModelAdmin):
    list_display = ('source', 'entity_type', 'internal_id', 'external_id', 'verified_at')


@admin.register(ServiceDelivery)
class ServiceDeliveryAdmin(admin.ModelAdmin):
    list_display = ('patient', 'code', 'quantity', 'unit_code', 'status', 'performed_at', 'reverses')
    list_filter = ('status',)


@admin.register(Dispensation)
class DispensationAdmin(admin.ModelAdmin):
    list_display = (
        'patient',
        'medication_code',
        'quantity',
        'unit_code',
        'status',
        'dispensed_at',
        'reverses',
    )
    list_filter = ('status',)
