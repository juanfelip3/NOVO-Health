import pytest
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from audit.models import AuditEvent
from audit.services import record_audit_event
from tenants.models import Tenant


@pytest.fixture(autouse=True)
def audit_test_settings(settings):
    settings.MFA_ENABLED = False
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def audit_setup(db):
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andina', tax_id='900333444-2')

    auditor_a = User.objects.create_user(email='auditor_a@ips.co', password='ClaveSegura!2026')
    basic_a = User.objects.create_user(email='basico_a@ips.co', password='ClaveSegura!2026')
    auditor_b = User.objects.create_user(email='auditor_b@ips.co', password='ClaveSegura!2026')

    role_auditor_a = Role.objects.create(
        tenant=tenant_a,
        name='Auditor A',
        permissions=['core.audit.view', 'core.role.view', 'core.role.manage'],
    )
    role_basic_a = Role.objects.create(
        tenant=tenant_a,
        name='Básico A',
        permissions=['core.branch.view'],
    )
    role_auditor_b = Role.objects.create(
        tenant=tenant_b,
        name='Auditor B',
        permissions=['core.audit.view'],
    )

    mem_auditor_a = Membership.objects.create(tenant=tenant_a, user=auditor_a)
    mem_basic_a = Membership.objects.create(tenant=tenant_a, user=basic_a)
    mem_auditor_b = Membership.objects.create(tenant=tenant_b, user=auditor_b)

    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_auditor_a, role=role_auditor_a)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_basic_a, role=role_basic_a)
    MembershipGrant.objects.create(tenant=tenant_b, membership=mem_auditor_b, role=role_auditor_b)

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'auditor_a': auditor_a,
        'basic_a': basic_a,
        'auditor_b': auditor_b,
        'mem_auditor_a': mem_auditor_a,
        'mem_auditor_b': mem_auditor_b,
    }


@pytest.mark.django_db
class TestAuditEventAppendOnlyAndIsolation:
    def test_audit_event_is_append_only_and_sanitizes_metadata(self, audit_setup):
        event = record_audit_event(
            tenant=audit_setup['tenant_a'],
            actor=audit_setup['mem_auditor_a'],
            action='auth.login',
            target_type='user',
            outcome=AuditEvent.Outcome.ALLOWED,
            metadata={
                'mfa': False,
                'password': 'no-debe-guardarse',
                'mfa_secret': 'no-debe-guardarse',
                'clinical_note': 'texto clínico prohibido',
            },
        )
        assert event.metadata == {'mfa': False}

        event.outcome = AuditEvent.Outcome.FAILED
        with pytest.raises(PermissionDenied):
            event.save()

        with pytest.raises(PermissionDenied):
            event.delete()

        with pytest.raises(PermissionDenied):
            AuditEvent.objects.filter(id=event.id).update(outcome=AuditEvent.Outcome.FAILED)

        with pytest.raises(PermissionDenied):
            AuditEvent.objects.filter(id=event.id).delete()

    def test_login_role_creation_and_denied_access_generate_audit_events(self, audit_setup):
        client_auditor = APIClient()
        login_res = client_auditor.post(
            '/api/v1/auth/login/',
            {'email': 'auditor_a@ips.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert login_res.status_code == 200
        assert 'X-Correlation-ID' in login_res.headers

        create_role = client_auditor.post(
            '/api/v1/roles/',
            {'name': 'Nuevo Rol', 'permissions': ['core.branch.view']},
            format='json',
        )
        assert create_role.status_code == 201

        # Usuario sin core.audit.view recibe 403 y eso queda auditado como access.denied
        client_basic = APIClient()
        client_basic.post(
            '/api/v1/auth/login/',
            {'email': 'basico_a@ips.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert client_basic.get('/api/v1/audit-events/').status_code == 403

        list_res = client_auditor.get('/api/v1/audit-events/')
        assert list_res.status_code == 200
        actions = {item['action'] for item in list_res.data['results']}
        assert {'auth.login', 'role.create', 'access.denied'}.issubset(actions)

        # Evento en Tenant B no es visible por Auditor A
        event_b = record_audit_event(
            tenant=audit_setup['tenant_b'],
            actor=audit_setup['mem_auditor_b'],
            action='role.create',
            target_type='role',
            outcome=AuditEvent.Outcome.ALLOWED,
        )
        assert client_auditor.get(f'/api/v1/audit-events/{event_b.id}/').status_code == 404
