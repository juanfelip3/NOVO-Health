import pytest
from django.core.cache import cache
from django.db import connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from audit.models import AuditEvent
from patients.models import Patient, PatientAuthorization, PatientIdentifier, PatientIdentityCase
from tenants.models import Tenant
from tenants.rls import clear_rls_tenant, set_rls_tenant


@pytest.fixture(autouse=True)
def patients_test_settings(settings):
    settings.MFA_ENABLED = False
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def two_tenants_patients(db):
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andina', tax_id='900333444-2')

    rec_a = User.objects.create_user(email='rec_a@caribe.co', password='ClaveSegura!2026')
    rec_b = User.objects.create_user(email='rec_b@andina.co', password='ClaveSegura!2026')

    role_a = Role.objects.create(
        tenant=tenant_a, name='Recepción A', permissions=['patients.view', 'patients.manage']
    )
    role_b = Role.objects.create(
        tenant=tenant_b, name='Recepción B', permissions=['patients.view', 'patients.manage']
    )

    mem_a = Membership.objects.create(tenant=tenant_a, user=rec_a)
    mem_b = Membership.objects.create(tenant=tenant_b, user=rec_b)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_a, role=role_a)
    MembershipGrant.objects.create(tenant=tenant_b, membership=mem_b, role=role_b)

    client_a = APIClient()
    client_a.post(
        '/api/v1/auth/login/',
        {'email': 'rec_a@caribe.co', 'password': 'ClaveSegura!2026'},
        format='json',
    )
    client_b = APIClient()
    client_b.post(
        '/api/v1/auth/login/',
        {'email': 'rec_b@andina.co', 'password': 'ClaveSegura!2026'},
        format='json',
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'client_a': client_a,
        'client_b': client_b,
    }


@pytest.mark.django_db
class TestPatientsIdentityAndDeduplication:
    def test_normalization_duplicate_opens_manual_case_without_merge_and_resolves(
        self, two_tenants_patients
    ):
        client_a = two_tenants_patients['client_a']
        client_b = two_tenants_patients['client_b']
        tenant_a = two_tenants_patients['tenant_a']

        # 1. Alta con documento con puntos/guiones -> se normaliza
        res1 = client_a.post(
            '/api/v1/patients/',
            {
                'given_names': 'María',
                'family_names': 'Pérez Demo',
                'id_type': 'cc',
                'id_value': '1.045.234-567',
                'municipality_code': '08001',
            },
            format='json',
        )
        assert res1.status_code == 201
        p1_id = res1.data['id']
        assert res1.data['identifiers'][0]['id_value'] == '1045234567'
        assert res1.data['identifiers'][0]['id_type'] == 'CC'

        # Búsqueda por documento normalizado funciona
        search_res = client_a.get('/api/v1/patients/?search=1.045.234')
        assert search_res.status_code == 200
        assert search_res.data['count'] == 1

        # 2. Mismo documento en Tenant B sí se permite (identidad es institucional, RN-02)
        res_b = client_b.post(
            '/api/v1/patients/',
            {
                'given_names': 'María',
                'family_names': 'Pérez En Otra IPS',
                'id_type': 'CC',
                'id_value': '1045234567',
            },
            format='json',
        )
        assert res_b.status_code == 201
        assert client_a.get(f"/api/v1/patients/{res_b.data['id']}/").status_code == 404

        # 3. Duplicado en el mismo Tenant A devuelve 409, abre PatientIdentityCase y NO fusiona
        dup_res = client_a.post(
            '/api/v1/patients/',
            {
                'given_names': 'Maria',
                'family_names': 'Perez Posible Duplicado',
                'id_type': 'CC',
                'id_value': '1045234567',
            },
            format='json',
        )
        assert dup_res.status_code == 409
        case_id = dup_res.data['identity_case_id']
        candidate_id = dup_res.data['candidate_patient_id']
        assert candidate_id != p1_id
        assert Patient.objects.get(id=candidate_id).status == Patient.Status.REVIEW
        assert AuditEvent.objects.filter(
            tenant=tenant_a, action='patient.duplicate.detected', target_id=case_id
        ).exists()

        # 4. Resolución manual del caso de identidad
        resolve_res = client_a.post(
            f'/api/v1/patient-identity-cases/{case_id}/resolve/',
            {'status': 'distinct', 'decision_reason': 'Se verificó que corresponde a homónimo.'},
            format='json',
        )
        assert resolve_res.status_code == 200
        assert resolve_res.data['status'] == PatientIdentityCase.Status.DISTINCT
        assert Patient.objects.get(id=candidate_id).status == Patient.Status.ACTIVE

    def test_payer_affiliation_and_authorization_revoke(self, two_tenants_patients):
        client_a = two_tenants_patients['client_a']
        p_res = client_a.post(
            '/api/v1/patients/',
            {'given_names': 'Carlos', 'family_names': 'Afiliado Demo', 'id_type': 'CC', 'id_value': '99887766'},
            format='json',
        )
        patient_id = p_res.data['id']

        payer_res = client_a.post(
            '/api/v1/payers/',
            {'name': 'EPS Test', 'payer_code': 'EPS-01'},
            format='json',
        )
        assert payer_res.status_code == 201

        aff_res = client_a.post(
            '/api/v1/affiliations/',
            {
                'patient': patient_id,
                'payer': payer_res.data['id'],
                'regime_code': 'contributivo',
                'source': 'consulta_bdua_sintetica',
            },
            format='json',
        )
        assert aff_res.status_code == 201

        auth_res = client_a.post(
            '/api/v1/patient-authorizations/',
            {
                'patient': patient_id,
                'purpose': 'representacion_asistencial',
                'legal_basis': 'ley_1581_autorizacion_expresa',
                'representative_ref': 'REP-001',
            },
            format='json',
        )
        assert auth_res.status_code == 201
        auth_id = auth_res.data['id']
        assert PatientAuthorization.objects.get(id=auth_id).is_effective() is True

        revoke_res = client_a.post(f'/api/v1/patient-authorizations/{auth_id}/revoke/')
        assert revoke_res.status_code == 200
        assert PatientAuthorization.objects.get(id=auth_id).is_effective() is False

        summary_res = client_a.get(f'/api/v1/patients/{patient_id}/summary/')
        assert summary_res.status_code == 200
        assert len(summary_res.data['affiliations']) == 1
        assert len(summary_res.data['authorizations']) == 1


@pytest.mark.django_db(transaction=True)
class TestPatientsPostgresRls:
    def test_rls_isolates_patient_tables(self, two_tenants_patients):
        if connection.vendor != 'postgresql':
            pytest.skip('Prueba exclusiva de PostgreSQL con RLS.')

        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'novo_health_app'")
            if cur.fetchone() is None:
                pytest.skip('Rol runtime novo_health_app no provisionado.')

        tenant_a = two_tenants_patients['tenant_a']
        tenant_b = two_tenants_patients['tenant_b']
        pa = Patient.objects.create(tenant=tenant_a, given_names='Ana', family_names='Tenant A')
        pb = Patient.objects.create(tenant=tenant_b, given_names='Beto', family_names='Tenant B')
        PatientIdentifier.objects.create(tenant=tenant_a, patient=pa, id_type='CC', id_value='A123')
        PatientIdentifier.objects.create(tenant=tenant_b, patient=pb, id_type='CC', id_value='B123')

        clear_rls_tenant(local=False)
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            cur.execute('SELECT count(*) FROM patient;')
            assert cur.fetchone()[0] == 0

        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            set_rls_tenant(tenant_a.id, local=True)
            cur.execute('SELECT id FROM patient;')
            assert {row[0] for row in cur.fetchall()} == {pa.id}
            cur.execute('SELECT id_value FROM patient_identifier;')
            assert {row[0] for row in cur.fetchall()} == {'A123'}
