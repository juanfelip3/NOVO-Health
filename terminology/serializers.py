from rest_framework import serializers

from .models import CatalogItem, CatalogRelease


class CatalogReleaseSerializer(serializers.ModelSerializer):
    items_count = serializers.IntegerField(source='items.count', read_only=True)

    class Meta:
        model = CatalogRelease
        fields = (
            'id',
            'catalog_key',
            'version',
            'valid_from',
            'valid_to',
            'source_url',
            'sha256',
            'status',
            'items_count',
            'created_at',
        )
        read_only_fields = ('id', 'status', 'items_count', 'created_at')

    def validate_sha256(self, value: str) -> str:
        cleaned = value.strip().lower()
        if len(cleaned) != 64:
            raise serializers.ValidationError('La huella SHA-256 debe tener 64 caracteres.')
        try:
            int(cleaned, 16)
        except ValueError as exc:
            raise serializers.ValidationError('La huella SHA-256 debe ser hexadecimal.') from exc
        return cleaned

    def validate(self, attrs):
        valid_from = attrs.get('valid_from')
        valid_to = attrs.get('valid_to')
        if valid_from and valid_to and valid_to < valid_from:
            raise serializers.ValidationError(
                {'valid_to': 'La fecha fin de vigencia no puede ser anterior al inicio.'}
            )
        return attrs


class CatalogItemSerializer(serializers.ModelSerializer):
    catalog_key = serializers.CharField(source='release.catalog_key', read_only=True)
    release_version = serializers.CharField(source='release.version', read_only=True)
    release_status = serializers.CharField(source='release.status', read_only=True)

    class Meta:
        model = CatalogItem
        fields = (
            'id',
            'release',
            'catalog_key',
            'release_version',
            'release_status',
            'code',
            'label',
            'metadata',
            'created_at',
        )
        read_only_fields = fields


class CatalogItemInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=60)
    label = serializers.CharField()
    metadata = serializers.DictField(required=False, default=dict)


class CatalogItemsImportSerializer(serializers.Serializer):
    items = CatalogItemInputSerializer(many=True, allow_empty=False)


class CatalogImportResultSerializer(serializers.Serializer):
    imported_count = serializers.IntegerField()
    release_id = serializers.UUIDField()


class CatalogRetireSerializer(serializers.Serializer):
    valid_to = serializers.DateField(required=False, allow_null=True)
