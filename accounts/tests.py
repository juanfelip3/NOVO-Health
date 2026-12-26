from datetime import timedelta

import pyotp
import pytest
from cryptography.fernet import Fernet
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from tenants.models import Branch, Tenant


@pytest.fixture(autouse=True)
def test_env_settings(settings):
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    settings.MFA_ENABLED = True
    settings.MFA_ENCRYPTION_KEY = Fernet.generate_key().decode('utf-8')
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def two_tenants(db):
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andina', tax_id='900333444-2')
    branch_a1 = Branch.objects.create(
        tenant=tenant_a,
        name='Sede Norte',
        reps_code='08001001',
        municipality_code='08001',
    )
    branch_a2 = Branch.objects.create(
        tenant=tenant_a,
        name='Sede Sur',
        reps_code='08001002',
        municipality_code='08001',
    )
    branch_b1 = Branch.objects.create(
        tenant=tenant_b,
        name='Sede Centro',
        reps_code='11001001',
        municipality_code='11001',
    )
    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'branch_a1': branch_a1,
        'branch_a2': branch_a2,
        'branch_b1': branch_b1,
    }


@pytest.mark.django_db
class TestCustomUserAndModels:
    def test_user_uses_argon2_and_normalizes_email(self):
        user = User.objects.create_user(
            email='  Admin@NovoHealth.CO  ',
            password='ClaveSegura!2026',
            full_name='Admin IPS',
        )
        assert user.email == 'admin@novohealth.co'
        assert user.password.startswith('argon2$')
        assert user.check_password('ClaveSegura!2026')

    def test_role_rejects_unknown_permissions(self, two_tenants):
        with pytest.raises(ValidationError):
            Role.objects.create(
                tenant=two_tenants['tenant_a'],
                name='Rol Inválido',
                permissions=['permiso.inexistente'],
            )

    def test_grant_rejects_cross_tenant_references(self, two_tenants):
        user = User.objects.create_user(email='doc@ips.co', password='ClaveSegura!2026')
        membership_a = Membership.objects.create(tenant=two_tenants['tenant_a'], user=user)
        role_b = Role.objects.create(
            tenant=two_tenants['tenant_b'],
            name='Médico',
            permissions=['clinical.encounter.view'],
        )
        with pytest.raises(ValidationError):
            MembershipGrant.objects.create(
                tenant=two_tenants['tenant_a'],
                membership=membership_a,
                role=role_b,
            )


@pytest.mark.django_db
class TestAuthAndMfaFlow:
    def test_login_mfa_enrollment_and_verification_with_replay_protection(self, two_tenants, settings):
        settings.DEBUG = True
        client = APIClient()

        user = User.objects.create_user(email='admin@caribe.co', password='ClaveSegura!2026')
        role = Role.objects.create(
            tenant=two_tenants['tenant_a'],
            name='Administrador IPS',
            permissions=['core.role.view', 'core.role.manage', 'core.branch.view'],
        )
        membership = Membership.objects.create(tenant=two_tenants['tenant_a'], user=user)
        MembershipGrant.objects.create(
            tenant=two_tenants['tenant_a'],
            membership=membership,
            role=role,
            branch=None,
        )

        # 1. CSRF y login inicial (sin MFA aún)
        assert client.get('/api/v1/auth/csrf/').status_code == 200
        res = client.post(
            '/api/v1/auth/login/',
            {'email': 'ADMIN@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert res.status_code == 200
        assert res.data['mfa_required'] is False
        assert res.data['context']['tenant']['id'] == str(two_tenants['tenant_a'].id)
        assert 'mfa_secret_encrypted' not in res.data['user']

        # 2. Configurar y confirmar MFA TOTP
        setup_res = client.post('/api/v1/auth/mfa/setup/')
        assert setup_res.status_code == 200
        secret = setup_res.data['secret']
        assert setup_res.data['otpauth_uri'].startswith('otpauth://totp/')

        code = pyotp.TOTP(secret).now()
        confirm_res = client.post('/api/v1/auth/mfa/confirm/', {'code': code}, format='json')
        assert confirm_res.status_code == 200

        user.refresh_from_db()
        assert user.mfa_enabled is True
        assert user.mfa_secret_encrypted != ''
        assert user.mfa_secret_encrypted != secret  # debe estar cifrado

        # 3. Logout y nuevo login exige paso MFA
        assert client.post('/api/v1/auth/logout/').status_code == 204
        cache.clear()  # nuevo ciclo para aceptar el código en el mismo segundo de test

        login_mfa = client.post(
            '/api/v1/auth/login/',
            {'email': 'admin@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert login_mfa.status_code == 200
        assert login_mfa.data['mfa_required'] is True

        # Antes de completar MFA no se permite acceso a /me/ ni recursos
        assert client.get('/api/v1/auth/me/').status_code == 403
        assert client.get('/api/v1/roles/').status_code == 403

        # Código inválido falla
        bad_verify = client.post('/api/v1/auth/mfa/verify/', {'code': '000000'}, format='json')
        assert bad_verify.status_code == 401

        # Código válido completa autenticación
        fresh_code = pyotp.TOTP(secret).now()
        verify_res = client.post('/api/v1/auth/mfa/verify/', {'code': fresh_code}, format='json')
        assert verify_res.status_code == 200
        assert verify_res.data['mfa_required'] is False
        assert client.get('/api/v1/auth/me/').status_code == 200
        assert client.get('/api/v1/roles/').status_code == 200

        # Anti-replay: reutilizar el mismo código tras logout es rechazado
        assert client.post('/api/v1/auth/logout/').status_code == 204
        client.post(
            '/api/v1/auth/login/',
            {'email': 'admin@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        replay_res = client.post('/api/v1/auth/mfa/verify/', {'code': fresh_code}, format='json')
        assert replay_res.status_code == 401

    def test_mfa_bypassed_when_disabled_in_development(self, two_tenants, settings):
        settings.MFA_ENABLED = False
        user = User.objects.create_user(
            email='dev@caribe.co',
            password='ClaveSegura!2026',
            mfa_enabled=True,
        )
        role = Role.objects.create(
            tenant=two_tenants['tenant_a'],
            name='Admin Dev',
            permissions=['core.role.view'],
        )
        membership = Membership.objects.create(tenant=two_tenants['tenant_a'], user=user)
        MembershipGrant.objects.create(
            tenant=two_tenants['tenant_a'],
            membership=membership,
            role=role,
            branch=None,
        )

        client = APIClient()
        res = client.post(
            '/api/v1/auth/login/',
            {'email': 'dev@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert res.status_code == 200
        assert res.data['mfa_required'] is False
        assert client.get('/api/v1/auth/me/').status_code == 200
        assert client.get('/api/v1/roles/').status_code == 200
        assert client.post('/api/v1/auth/mfa/setup/').status_code == 400
        assert client.post('/api/v1/auth/mfa/verify/', {'code': '123456'}, format='json').status_code == 400

    def test_login_invalid_credentials_and_rate_limit(self):
        client = APIClient()
        for _ in range(10):
            res = client.post(
                '/api/v1/auth/login/',
                {'email': 'nadie@caribe.co', 'password': 'PasswordIncorrecto1'},
                format='json',
            )
            assert res.status_code == 401

        limited = client.post(
            '/api/v1/auth/login/',
            {'email': 'nadie@caribe.co', 'password': 'PasswordIncorrecto1'},
            format='json',
        )
        assert limited.status_code == 429


@pytest.mark.django_db
class TestTenantIsolationAndPermissions:
    def test_cross_tenant_isolation_and_context_switch(self, two_tenants):
        admin_a = User.objects.create_user(email='admin_a@caribe.co', password='ClaveSegura!2026')
        user_b = User.objects.create_user(email='user_b@andina.co', password='ClaveSegura!2026')

        role_admin_a = Role.objects.create(
            tenant=two_tenants['tenant_a'],
            name='Admin A',
            permissions=[
                'core.branch.view',
                'core.branch.manage',
                'core.role.view',
                'core.role.manage',
                'core.membership.view',
                'core.membership.manage',
                'core.grant.view',
                'core.grant.manage',
            ],
        )
        role_b = Role.objects.create(
            tenant=two_tenants['tenant_b'],
            name='Admin B',
            permissions=['core.role.view'],
        )
        mem_a = Membership.objects.create(tenant=two_tenants['tenant_a'], user=admin_a)
        mem_b = Membership.objects.create(tenant=two_tenants['tenant_b'], user=user_b)
        MembershipGrant.objects.create(
            tenant=two_tenants['tenant_a'],
            membership=mem_a,
            role=role_admin_a,
            branch=None,
        )

        client = APIClient()
        res = client.post(
            '/api/v1/auth/login/',
            {'email': 'admin_a@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert res.status_code == 200

        # No puede cambiar de contexto hacia Tenant B
        switch_b = client.post(
            '/api/v1/auth/context/',
            {'tenant_id': str(two_tenants['tenant_b'].id)},
            format='json',
        )
        assert switch_b.status_code == 403

        # Sí puede cambiar de contexto a una sede de su propio tenant
        switch_branch = client.post(
            '/api/v1/auth/context/',
            {
                'tenant_id': str(two_tenants['tenant_a'].id),
                'branch_id': str(two_tenants['branch_a1'].id),
            },
            format='json',
        )
        assert switch_branch.status_code == 200
        assert switch_branch.data['context']['branch']['id'] == str(two_tenants['branch_a1'].id)

        # No puede leer rol, sede ni membresía de Tenant B aunque conozca sus UUIDs
        assert client.get(f"/api/v1/roles/{role_b.id}/").status_code == 404
        assert client.get(f"/api/v1/branches/{two_tenants['branch_b1'].id}/").status_code == 404
        assert client.get(f"/api/v1/memberships/{mem_b.id}/").status_code == 404

        # No puede crear un grant referenciando entidades de Tenant B
        bad_grant = client.post(
            '/api/v1/grants/',
            {
                'membership': str(mem_b.id),
                'role': str(role_admin_a.id),
            },
            format='json',
        )
        assert bad_grant.status_code == 400

    def test_expired_revoked_grant_and_suspended_membership_deny_access(self, two_tenants):
        user = User.objects.create_user(email='gestor@caribe.co', password='ClaveSegura!2026')
        role = Role.objects.create(
            tenant=two_tenants['tenant_a'],
            name='Lector Sedes',
            permissions=['core.branch.view'],
        )
        membership = Membership.objects.create(tenant=two_tenants['tenant_a'], user=user)
        grant = MembershipGrant.objects.create(
            tenant=two_tenants['tenant_a'],
            membership=membership,
            role=role,
            branch=two_tenants['branch_a1'],
            valid_from=timezone.now() - timedelta(days=1),
            valid_until=timezone.now() + timedelta(days=1),
        )

        client = APIClient()
        res = client.post(
            '/api/v1/auth/login/',
            {'email': 'gestor@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert res.status_code == 200
        assert client.get('/api/v1/branches/').status_code == 200
        # Sin permiso core.branch.manage no puede crear sede
        assert (
            client.post(
                '/api/v1/branches/',
                {'name': 'Nueva Sede', 'municipality_code': '08001'},
                format='json',
            ).status_code
            == 403
        )

        # Revocar grant niega acceso de inmediato
        grant.revoke()
        assert client.get('/api/v1/branches/').status_code == 403

        # Grant vencido también niega acceso
        expired_grant = MembershipGrant.objects.create(
            tenant=two_tenants['tenant_a'],
            membership=membership,
            role=role,
            branch=two_tenants['branch_a1'],
            valid_from=timezone.now() - timedelta(days=5),
            valid_until=timezone.now() - timedelta(minutes=1),
        )
        assert client.get('/api/v1/branches/').status_code == 403

        # Grant activo pero membresía suspendida niega acceso
        expired_grant.revoke()
        MembershipGrant.objects.create(
            tenant=two_tenants['tenant_a'],
            membership=membership,
            role=role,
            branch=two_tenants['branch_a1'],
        )
        assert client.get('/api/v1/branches/').status_code == 200
        membership.status = Membership.Status.SUSPENDED
        membership.save(update_fields=['status', 'updated_at'])
        assert client.get('/api/v1/branches/').status_code == 403

    def test_saas_superuser_has_no_implicit_tenant_access(self, two_tenants):
        User.objects.create_superuser(email='ops@novo.co', password='ClaveSegura!2026')
        client = APIClient()
        login_res = client.post(
            '/api/v1/auth/login/',
            {'email': 'ops@novo.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )
        assert login_res.status_code == 200
        assert login_res.data['context'] is None
        assert client.get('/api/v1/branches/').status_code == 403
        assert client.get('/api/v1/roles/').status_code == 403


@pytest.mark.django_db
class TestSwaggerAndOpenApi:
    def test_swagger_redoc_and_schema_endpoints_work_with_local_sidecar(self):
        staff = User.objects.create_superuser(email='docs@novo.co', password='ClaveSegura!2026')
        client = APIClient()
        client.force_authenticate(user=staff)

        schema_res = client.get('/api/schema/', HTTP_ACCEPT='application/json')
        assert schema_res.status_code == 200
        assert '/api/v1/auth/login/' in schema_res.data['paths']
        assert '/api/v1/roles/' in schema_res.data['paths']
        assert '/api/v1/branches/' in schema_res.data['paths']

        docs_res = client.get('/api/docs/')
        assert docs_res.status_code == 200
        html = docs_res.content.decode('utf-8')
        assert 'swagger-ui' in html
        assert 'cdn.jsdelivr.net' not in html
        assert 'Content-Security-Policy' in docs_res.headers

        redoc_res = client.get('/api/redoc/')
        assert redoc_res.status_code == 200
        assert 'cdn.jsdelivr.net' not in redoc_res.content.decode('utf-8')


@pytest.mark.django_db
class TestSeedDevUsersCommand:
    def test_seed_dev_users_blocked_when_debug_false(self, settings):
        settings.DEBUG = False
        with pytest.raises(CommandError):
            call_command('seed_dev_users')

    def test_seed_dev_users_creates_roles_and_is_idempotent(self, settings):
        settings.DEBUG = True
        call_command('seed_dev_users', password='TestSeedPassword!2026')
        call_command('seed_dev_users', password='TestSeedPassword!2026')

        assert Tenant.objects.filter(tax_id='900000001-1').count() == 1
        assert Branch.objects.filter(tenant__tax_id='900000001-1').count() == 2
        assert Role.objects.filter(tenant__tax_id='900000001-1').count() == 6
        assert User.objects.count() == 7

        admin_role = Role.objects.get(name='Administrador IPS')
        assert 'clinical.encounter.manage' not in admin_role.permissions

        operator = User.objects.get(email='operador@novohealth.local')
        assert operator.is_superuser is True
        assert Membership.objects.filter(user=operator).count() == 0

    def test_seed_all_dev_populates_all_business_tables_idempotently(self, settings, tmp_path):
        from audit.models import AuditEvent
        from billing.models import (
            BillingAdjustment,
            BillingAdjustmentItem,
            Claim,
            ClaimResponse,
            Contract,
            Filing,
            Invoice,
            InvoiceItem,
            InvoiceItemAllocation,
            InvoiceParty,
            Payment,
            PaymentAllocation,
            Receivable,
            Tariff,
        )
        from clinical.models import (
            ClinicalAmendment,
            ClinicalHistory,
            ClinicalNote,
            ClinicalTemplate,
            Diagnosis,
            Encounter,
            EncounterSnapshot,
            MedicalRecord,
            Observation,
        )
        from documents.models import Document
        from events.models import InboxEvent, OutboxEvent
        from orders.models import (
            Authorization,
            Dispensation,
            ExternalIdentifier,
            MedicalOrder,
            OrderItem,
            ServiceDelivery,
            SourceSystem,
        )
        from patients.models import (
            Affiliation,
            Patient,
            PatientAuthorization,
            PatientIdentifier,
            PatientIdentityCase,
            Payer,
        )
        from practitioners.models import Practitioner, PractitionerService, Service
        from regulatory.models import (
            IntegrationAttempt,
            IntegrationConfig,
            IntegrationOperation,
            RdaDocument,
            RdaSubmission,
            RegulatoryRelease,
            RipsDocument,
            RipsSubmission,
            ValidationResult,
            ValidationRule,
            ValidationRun,
        )
        from scheduling.models import Admission, Appointment, ScheduleBlock
        from terminology.models import CatalogItem, CatalogRelease
        from trace.models import (
            AlertAction,
            CareAlert,
            CareJourney,
            CareRequirement,
            CareRequirementEvidence,
            MetricSnapshot,
            Reconciliation,
            ReconciliationEvidence,
            SourceCoverage,
            TraceEvent,
        )

        settings.DEBUG = True
        settings.PRIVATE_STORAGE_ROOT = str(tmp_path / 'seed_storage')

        call_command('seed_all_dev', password='TestSeedPassword!2026')
        call_command('seed_all_dev', password='TestSeedPassword!2026')

        for model_cls in (
            Tenant,
            Branch,
            User,
            Role,
            Membership,
            MembershipGrant,
            AuditEvent,
            Document,
            OutboxEvent,
            InboxEvent,
            CatalogRelease,
            CatalogItem,
            Practitioner,
            Service,
            PractitionerService,
            Payer,
            Patient,
            PatientIdentifier,
            PatientIdentityCase,
            Affiliation,
            PatientAuthorization,
            ScheduleBlock,
            Appointment,
            Admission,
            MedicalRecord,
            ClinicalTemplate,
            Encounter,
            EncounterSnapshot,
            ClinicalNote,
            ClinicalAmendment,
            ClinicalHistory,
            Observation,
            Diagnosis,
            MedicalOrder,
            OrderItem,
            Authorization,
            SourceSystem,
            ExternalIdentifier,
            ServiceDelivery,
            Dispensation,
            Contract,
            Tariff,
            Invoice,
            InvoiceParty,
            InvoiceItem,
            InvoiceItemAllocation,
            BillingAdjustment,
            BillingAdjustmentItem,
            Filing,
            Claim,
            ClaimResponse,
            Receivable,
            Payment,
            PaymentAllocation,
            RegulatoryRelease,
            ValidationRule,
            IntegrationConfig,
            IntegrationOperation,
            IntegrationAttempt,
            RipsDocument,
            RipsSubmission,
            RdaDocument,
            RdaSubmission,
            ValidationRun,
            ValidationResult,
            SourceCoverage,
            CareJourney,
            CareRequirement,
            CareRequirementEvidence,
            TraceEvent,
            Reconciliation,
            ReconciliationEvidence,
            CareAlert,
            AlertAction,
            MetricSnapshot,
        ):
            assert model_cls.objects.count() >= 1, f'Tabla vacía: {model_cls._meta.db_table}'
