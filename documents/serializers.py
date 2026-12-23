from rest_framework import serializers

from .models import Document


class DocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = (
            'id',
            'original_filename',
            'media_type',
            'size_bytes',
            'sha256',
            'classification',
            'previous_version',
            'retention_until',
            'legal_hold',
            'created_at',
        )
        read_only_fields = (
            'id',
            'original_filename',
            'media_type',
            'size_bytes',
            'sha256',
            'classification',
            'previous_version',
            'created_at',
        )


class DocumentUploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    classification = serializers.ChoiceField(
        choices=Document.Classification.choices,
        default=Document.Classification.OTHER,
    )
    previous_version = serializers.UUIDField(required=False, allow_null=True, default=None)
    retention_until = serializers.DateField(required=False, allow_null=True, default=None)
    legal_hold = serializers.BooleanField(required=False, default=False)


class DocumentUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = ('retention_until', 'legal_hold')
