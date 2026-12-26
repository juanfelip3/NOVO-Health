from datetime import date

import pytest
from django.core.cache import cache
from django.db import connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from practitioners.models import Practitioner, PractitionerService, Service
from practitioners.services import is_practitioner_authorized_for_service
from tenants.models import Branch, Tenant
from tenants.rls import clear_rls_tenant, set_rls_tenant


@pytest.fixture(autouse=True)
def practitioners_test_settings(settings):
    settings.MFA_ENABLED = False
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def two_tenants_practitioners(db):
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andina', tax_id='900333444-2')
    branch_a = Branch.objects.create(tenant=tenant_a, name='Sede Norte', municipality_code='08001')
    branch_b = Branch.objects.create(tenant=tenant_b, name='Sede Centro', municipality_code='11001')

    admin_a = User.objects.create_user(email='adm_p@caribe.co', password='ClaveSegura!2026')
    role_a = Role.objects.create(
        tenant=tenant_a,
        name='Admin Pract A',
        permissions=['core.practitioner.view', 'core.practitioner.manage'],
    )
    mem_a = Membership.objects.create(tenant=tenant_a, user=admin_a)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_a, role=role_a)

    client_a = APIClient()
    client_a.post(
        '/api/v1/auth/login/',
        {'email': 'adm_p@caribe.co', 'password': 'ClaveSegura!2026'},
        format='json',
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'branch_a': branch_a,
        'branch_b': branch_b,
        'client_a': client_a,
    }


@pytest.mark.django_db
class TestPractitionersAndServices:
    def test_crud_overlap_prevention_authorization_and_cross_tenant_isolation(
        self, two_tenants_practitioners
    ):
        client_a = two_tenants_practitioners['client_a']
        tenant_a = two_tenants_practitioners['tenant_a']
        tenant_b = two_tenants_practitioners['tenant_b']
        branch_a = two_tenants_practitioners['branch_a']
        branch_b = two_tenants_practitioners['branch_b']

        # Crear profesional y servicio en Tenant A
        p_res = client_a.post(
            '/api/v1/practitioners/',
            {
                'id_type': 'cc',
                'id_number': '1001234567',
                'display_name': 'Dra. Ana Medicina',
                'registration_ref': 'RETHUS-999',
                'specialty_code': 'MED-GEN',
            },
            format='json',
        )
        assert p_res.status_code == 201
        pract_id = p_res.data['id']

        s_res = client_a.post(
            '/api/v1/services/',
            {
                'branch': str(branch_a.id),
                'name': 'Medicina General',
                'service_code': 'MG-01',
                'modality_code': 'intramural',
            },
            format='json',
        )
        assert s_res.status_code == 201
        service_id = s_res.data['id']

        # No permite crear servicio en sede de Tenant B
        bad_srv = client_a.post(
            '/api/v1/services/',
            {
                'branch': str(branch_b.id),
                'name': 'Servicio Ajeno',
                'service_code': 'MG-99',
                'modality_code': 'intramural',
            },
            format='json',
        )
        assert bad_srv.status_code == 400

        # Asignar profesional a servicio
        assign_res = client_a.post(
            '/api/v1/practitioner-services/',
            {
                'practitioner': pract_id,
                'service': service_id,
                'valid_from': '2026-01-01',
                'valid_to': '2026-06-30',
            },
            format='json',
        )
        assert assign_res.status_code == 201

        # Bloquea intervalo solapado
        overlap_res = client_a.post(
            '/api/v1/practitioner-services/',
            {
                'practitioner': pract_id,
                'service': service_id,
                'valid_from': '2026-06-01',
                'valid_to': '2026-12-31',
            },
            format='json',
        )
        assert overlap_res.status_code == 400

        # Verifica autorización vigente vs fuera de vigencia vs profesional inactivo (HU-CORE-03)
        assert is_practitioner_authorized_for_service(
            tenant_id=tenant_a.id,
            practitioner_id=pract_id,
            service_id=service_id,
            on_date=date(2026, 3, 15),
        )
        assert not is_practitioner_authorized_for_service(
            tenant_id=tenant_a.id,
            practitioner_id=pract_id,
            service_id=service_id,
            on_date=date(2026, 8, 1),
        )

        patch_res = client_a.patch(
            f'/api/v1/practitioners/{pract_id}/',
            {'status': 'inactive'},
            format='json',
        )
        assert patch_res.status_code == 200
        assert not is_practitioner_authorized_for_service(
            tenant_id=tenant_a.id,
            practitioner_id=pract_id,
            service_id=service_id,
            on_date=date(2026, 3, 15),
        )

        # Aislamiento: profesional de Tenant B devuelve 404 para Tenant A
        pract_b = Practitioner.objects.create(
            tenant=tenant_b,
            id_type='CC',
            id_number='200222333',
            display_name='Dr. Tenant B',
        )
        assert client_a.get(f'/api/v1/practitioners/{pract_b.id}/').status_code == 404


@pytest.mark.django_db(transaction=True)
class TestPractitionersPostgresRls:
    def test_rls_isolates_practitioner_and_service_tables(self, two_tenants_practitioners):
        if connection.vendor != 'postgresql':
            pytest.skip('Prueba exclusiva de PostgreSQL con RLS.')

        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'novo_health_app'")
            if cur.fetchone() is None:
                pytest.skip('Rol runtime novo_health_app no provisionado.')

        tenant_a = two_tenants_practitioners['tenant_a']
        tenant_b = two_tenants_practitioners['tenant_b']
        branch_a = two_tenants_practitioners['branch_a']
        branch_b = two_tenants_practitioners['branch_b']

        p_a = Practitioner.objects.create(
            tenant=tenant_a, id_type='CC', id_number='111', display_name='Dr. A'
        )
        p_b = Practitioner.objects.create(
            tenant=tenant_b, id_type='CC', id_number='222', display_name='Dr. B'
        )
        s_a = Service.objects.create(
            tenant=tenant_a, branch=branch_a, name='Srv A', service_code='A1', modality_code='intramural'
        )
        s_b = Service.objects.create(
            tenant=tenant_b, branch=branch_b, name='Srv B', service_code='B1', modality_code='intramural'
        )
        PractitionerService.objects.create(
            tenant=tenant_a, practitioner=p_a, service=s_a, valid_from=date(2026, 1, 1)
        )
        PractitionerService.objects.create(
            tenant=tenant_b, practitioner=p_b, service=s_b, valid_from=date(2026, 1, 1)
        )

        clear_rls_tenant(local=False)
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            cur.execute('SELECT count(*) FROM practitioner;')
            assert cur.fetchone()[0] == 0

        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            set_rls_tenant(tenant_a.id, local=True)
            cur.execute('SELECT id FROM practitioner;')
            assert {row[0] for row in cur.fetchall()} == {p_a.id}
            cur.execute('SELECT id FROM service;')
            assert {row[0] for row in cur.fetchall()} == {s_a.id}
