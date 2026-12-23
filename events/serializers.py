from rest_framework import serializers

from .models import OutboxEvent


class OutboxEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutboxEvent
        fields = (
            'id',
            'event_type',
            'event_version',
            'aggregate_type',
            'aggregate_id',
            'aggregate_version',
            'correlation_id',
            'causation_id',
            'occurred_at',
            'payload',
            'publish_status',
            'lease_until',
            'attempts',
            'last_error',
            'created_at',
            'updated_at',
        )
        read_only_fields = fields
