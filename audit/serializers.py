from rest_framework import serializers

from .models import AuditEvent


class AuditEventSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source='actor.user.email', read_only=True, default=None)

    class Meta:
        model = AuditEvent
        fields = (
            'id',
            'actor',
            'actor_email',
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
        read_only_fields = fields
