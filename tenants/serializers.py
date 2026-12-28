from rest_framework import serializers

from .models import Branch, Tenant


class TenantSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Tenant
        fields = ('id', 'legal_name', 'tax_id', 'status', 'timezone')
        read_only_fields = fields


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = (
            'id',
            'name',
            'reps_code',
            'municipality_code',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate_reps_code(self, value):
        if value is None:
            return None
        cleaned = value.strip().upper()
        if not cleaned:
            return None

        request = self.context.get('request')
        tenant = getattr(getattr(request, 'tenant_context', None), 'tenant', None)
        if tenant is not None:
            qs = Branch.objects.filter(tenant=tenant, reps_code=cleaned)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError(
                    'Ya existe una sede con este código REPS en la institución.'
                )
        return cleaned
