from django.contrib import admin

from .models import InboxEvent, OutboxEvent


@admin.register(OutboxEvent)
class OutboxEventAdmin(admin.ModelAdmin):
    list_display = (
        'occurred_at',
        'tenant',
        'event_type',
        'event_version',
        'publish_status',
        'attempts',
    )
    list_filter = ('publish_status', 'event_type', 'tenant')
    search_fields = ('event_type', 'aggregate_type', 'correlation_id')
    readonly_fields = (
        'id',
        'tenant',
        'event_type',
        'event_version',
        'aggregate_type',
        'aggregate_id',
        'aggregate_version',
        'correlation_id',
        'causation_id',
        'occurred_at',
        'payload',
        'created_at',
        'updated_at',
    )


@admin.register(InboxEvent)
class InboxEventAdmin(admin.ModelAdmin):
    list_display = ('processed_at', 'tenant', 'consumer_key', 'event')
    list_filter = ('consumer_key', 'tenant')
    readonly_fields = ('id', 'tenant', 'event', 'consumer_key', 'processed_at', 'created_at')
