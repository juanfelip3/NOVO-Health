import pytest
from django.db import IntegrityError

from tenants.models import Branch, Tenant


@pytest.mark.django_db
class TestTenantAndBranchModels:
    def test_tenant_normalizes_tax_id(self):
        tenant = Tenant.objects.create(legal_name='IPS Demo', tax_id='  900555666-9 ')
        assert tenant.tax_id == '900555666-9'
        assert tenant.is_active is True

    def test_branch_reps_code_unique_per_tenant_only_when_present(self):
        tenant_a = Tenant.objects.create(legal_name='IPS A', tax_id='900100100-1')
        tenant_b = Tenant.objects.create(legal_name='IPS B', tax_id='900200200-2')

        # Múltiples sedes con reps_code=None permitidas
        Branch.objects.create(tenant=tenant_a, name='Sede 1', reps_code=None, municipality_code='08001')
        Branch.objects.create(tenant=tenant_a, name='Sede 2', reps_code='', municipality_code='08001')

        # Mismo reps_code en distinto tenant permitido
        Branch.objects.create(tenant=tenant_a, name='Sede 3', reps_code='08001999', municipality_code='08001')
        Branch.objects.create(tenant=tenant_b, name='Sede B1', reps_code='08001999', municipality_code='08001')

        # Duplicado en mismo tenant rechazado
        with pytest.raises(IntegrityError):
            Branch.objects.create(tenant=tenant_a, name='Sede 4', reps_code='08001999', municipality_code='08001')
