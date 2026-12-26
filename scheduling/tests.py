from datetime import UTC, date, datetime

import pytest
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from patients.models import Patient, Payer
from practitioners.models import Practitioner, PractitionerService, Service
from scheduling.models import Admission, Appointment, ScheduleBlock
from tenants.models import Branch, Tenant
from tenants.rls import clear_rls_tenant, set_rls_tenant


@pytest.fixture(autouse=True)
def scheduling_test_settings(settings):
    settings.MFA_ENABLED = False
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def scheduling_setup(db):
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andina', tax_id='900333444-2')
    branch_a = Branch.objects.create(tenant=tenant_a, name='Sede Norte', municipality_code='08001')
    branch_b = Branch.objects.create(tenant=tenant_b, name='Sede Centro', municipality_code='11001')

    user_a = User.objects.create_user(email='agenda_a@caribe.co', password='ClaveSegura!2026')
    role_a = Role.objects.create(
        tenant=tenant_a,
        name='Recepción Agenda A',
        permissions=['scheduling.view', 'scheduling.manage', 'admissions.manage'],
    )
    mem_a = Membership.objects.create(tenant=tenant_a, user=user_a)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_a, role=role_a)

    pract_a = Practitioner.objects.create(
        tenant=tenant_a, id_type='CC', id_number='101', display_name='Dr. Caribe'
    )
    service_a = Service.objects.create(
        tenant=tenant_a,
        branch=branch_a,
        name='Medicina General',
        service_code='MG-01',
        modality_code='intramural',
    )
    PractitionerService.objects.create(
        tenant=tenant_a,
        practitioner=pract_a,
        service=service_a,
        valid_from=date(2026, 1, 1),
    )

    patient_a1 = Patient.objects.create(tenant=tenant_a, given_names='Ana', family_names='Uno')
    patient_a2 = Patient.objects.create(tenant=tenant_a, given_names='Luis', family_names='Dos')
    payer_a = Payer.objects.create(tenant=tenant_a, name='EPS A', payer_code='EPS-A')

    client_a = APIClient()
    client_a.post(
        '/api/v1/auth/login/',
        {'email': 'agenda_a@caribe.co', 'password': 'ClaveSegura!2026'},
        format='json',
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'branch_a': branch_a,
        'branch_b': branch_b,
        'pract_a': pract_a,
        'service_a': service_a,
        'patient_a1': patient_a1,
        'patient_a2': patient_a2,
        'payer_a': payer_a,
        'client_a': client_a,
    }


@pytest.mark.django_db
class TestSchedulingAndAdmissions:
    def test_booking_conflicts_blocks_reschedule_and_cancel(self, scheduling_setup):
        client_a = scheduling_setup['client_a']
        pract_a = scheduling_setup['pract_a']
        service_a = scheduling_setup['service_a']
        p1 = scheduling_setup['patient_a1']
        p2 = scheduling_setup['patient_a2']

        # Crear disponibilidad 08:00-12:00 y bloqueo 10:00-10:30
        avail_res = client_a.post(
            '/api/v1/schedule-blocks/',
            {
                'practitioner': str(pract_a.id),
                'service': str(service_a.id),
                'starts_at': '2026-12-28T08:00:00Z',
                'ends_at': '2026-12-28T12:00:00Z',
                'kind': 'available',
            },
            format='json',
        )
        assert avail_res.status_code == 201

        block_res = client_a.post(
            '/api/v1/schedule-blocks/',
            {
                'practitioner': str(pract_a.id),
                'starts_at': '2026-12-28T10:00:00Z',
                'ends_at': '2026-12-28T10:30:00Z',
                'kind': 'blocked',
                'reason': 'Reunión clínica',
            },
            format='json',
        )
        assert block_res.status_code == 201

        # Cita fuera de disponibilidad -> 409
        outside_res = client_a.post(
            '/api/v1/appointments/',
            {
                'patient': str(p1.id),
                'practitioner': str(pract_a.id),
                'service': str(service_a.id),
                'starts_at': '2026-12-28T14:00:00Z',
                'ends_at': '2026-12-28T14:30:00Z',
            },
            format='json',
        )
        assert outside_res.status_code == 409

        # Cita sobre bloqueo -> 409
        blocked_res = client_a.post(
            '/api/v1/appointments/',
            {
                'patient': str(p1.id),
                'practitioner': str(pract_a.id),
                'service': str(service_a.id),
                'starts_at': '2026-12-28T10:00:00Z',
                'ends_at': '2026-12-28T10:20:00Z',
            },
            format='json',
        )
        assert blocked_res.status_code == 409

        # Cita válida 08:30-09:00
        ok_res = client_a.post(
            '/api/v1/appointments/',
            {
                'patient': str(p1.id),
                'practitioner': str(pract_a.id),
                'service': str(service_a.id),
                'starts_at': '2026-12-28T08:30:00Z',
                'ends_at': '2026-12-28T09:00:00Z',
            },
            format='json',
        )
        assert ok_res.status_code == 201
        appt_id = ok_res.data['id']

        # Solapamiento parcial 08:45-09:15 -> 409
        overlap_res = client_a.post(
            '/api/v1/appointments/',
            {
                'patient': str(p2.id),
                'practitioner': str(pract_a.id),
                'service': str(service_a.id),
                'starts_at': '2026-12-28T08:45:00Z',
                'ends_at': '2026-12-28T09:15:00Z',
            },
            format='json',
        )
        assert overlap_res.status_code == 409

        # Reprogramación válida a 09:00-09:30
        resched_res = client_a.post(
            f'/api/v1/appointments/{appt_id}/reschedule/',
            {
                'starts_at': '2026-12-28T09:00:00Z',
                'ends_at': '2026-12-28T09:30:00Z',
                'reason': 'Solicitud del paciente',
            },
            format='json',
        )
        assert resched_res.status_code == 200

        # Cancelación libera el horario
        cancel_res = client_a.post(f'/api/v1/appointments/{appt_id}/cancel/')
        assert cancel_res.status_code == 200
        assert cancel_res.data['status'] == Appointment.Status.CANCELLED

        rebook_res = client_a.post(
            '/api/v1/appointments/',
            {
                'patient': str(p2.id),
                'practitioner': str(pract_a.id),
                'service': str(service_a.id),
                'starts_at': '2026-12-28T09:00:00Z',
                'ends_at': '2026-12-28T09:30:00Z',
            },
            format='json',
        )
        assert rebook_res.status_code == 201

    def test_admissions_with_and_without_appointment_and_patient_consistency(self, scheduling_setup):
        client_a = scheduling_setup['client_a']
        branch_a = scheduling_setup['branch_a']
        pract_a = scheduling_setup['pract_a']
        service_a = scheduling_setup['service_a']
        p1 = scheduling_setup['patient_a1']
        p2 = scheduling_setup['patient_a2']
        payer_a = scheduling_setup['payer_a']

        # 1. Admisión sin cita y con cobertura desconocida explícita (RN-03)
        walkin_res = client_a.post(
            '/api/v1/admissions/',
            {
                'patient': str(p1.id),
                'branch': str(branch_a.id),
                'coverage_status': 'unknown',
            },
            format='json',
        )
        assert walkin_res.status_code == 201
        assert walkin_res.data['coverage_status'] == Admission.CoverageStatus.UNKNOWN
        assert walkin_res.data['appointment'] is None

        # 2. Admisión con cita de otro paciente debe rechazarse (DB-06)
        appt = Appointment.objects.create(
            tenant=scheduling_setup['tenant_a'],
            patient=p1,
            practitioner=pract_a,
            service=service_a,
            starts_at=datetime(2026, 12, 29, 9, 0, tzinfo=UTC),
            ends_at=datetime(2026, 12, 29, 9, 30, tzinfo=UTC),
        )
        mismatch_res = client_a.post(
            '/api/v1/admissions/',
            {
                'patient': str(p2.id),
                'appointment': str(appt.id),
                'branch': str(branch_a.id),
                'payer': str(payer_a.id),
                'coverage_status': 'verified',
            },
            format='json',
        )
        assert mismatch_res.status_code == 400

        # 3. Admisión con cita del mismo paciente funciona y marca cita como attended
        valid_res = client_a.post(
            '/api/v1/admissions/',
            {
                'patient': str(p1.id),
                'appointment': str(appt.id),
                'branch': str(branch_a.id),
                'payer': str(payer_a.id),
                'coverage_status': 'verified',
            },
            format='json',
        )
        assert valid_res.status_code == 201
        appt.refresh_from_db()
        assert appt.status == Appointment.Status.ATTENDED


@pytest.mark.django_db(transaction=True)
class TestSchedulingPostgresGistAndRls:
    def test_postgres_gist_constraint_and_rls_isolation(self, scheduling_setup):
        if connection.vendor != 'postgresql':
            pytest.skip('Prueba exclusiva de PostgreSQL con GiST y RLS.')

        tenant_a = scheduling_setup['tenant_a']
        tenant_b = scheduling_setup['tenant_b']
        branch_a = scheduling_setup['branch_a']
        branch_b = scheduling_setup['branch_b']
        pract_a = scheduling_setup['pract_a']
        service_a = scheduling_setup['service_a']
        p1 = scheduling_setup['patient_a1']
        p2 = scheduling_setup['patient_a2']

        # 1. Prueba directa del constraint GiST saltando el servicio de aplicación (DB-05)
        appt_a = Appointment.objects.create(
            tenant=tenant_a,
            patient=p1,
            practitioner=pract_a,
            service=service_a,
            starts_at=datetime(2026, 12, 30, 10, 0, tzinfo=UTC),
            ends_at=datetime(2026, 12, 30, 10, 30, tzinfo=UTC),
        )
        with pytest.raises(IntegrityError), transaction.atomic():
            Appointment.objects.create(
                tenant=tenant_a,
                patient=p2,
                practitioner=pract_a,
                service=service_a,
                starts_at=datetime(2026, 12, 30, 10, 15, tzinfo=UTC),
                ends_at=datetime(2026, 12, 30, 10, 45, tzinfo=UTC),
            )

        # 2. RLS en schedule_block, appointment y admission
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'novo_health_app'")
            if cur.fetchone() is None:
                pytest.skip('Rol runtime novo_health_app no provisionado.')

        pb = Patient.objects.create(tenant=tenant_b, given_names='Paciente', family_names='B')
        Admission.objects.create(tenant=tenant_a, patient=p1, branch=branch_a)
        Admission.objects.create(tenant=tenant_b, patient=pb, branch=branch_b)
        ScheduleBlock.objects.create(
            tenant=tenant_a,
            practitioner=pract_a,
            starts_at=datetime(2026, 12, 30, 8, 0, tzinfo=UTC),
            ends_at=datetime(2026, 12, 30, 12, 0, tzinfo=UTC),
        )

        clear_rls_tenant(local=False)
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            cur.execute('SELECT count(*) FROM appointment;')
            assert cur.fetchone()[0] == 0
            cur.execute('SELECT count(*) FROM admission;')
            assert cur.fetchone()[0] == 0

        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            set_rls_tenant(tenant_a.id, local=True)
            cur.execute('SELECT id FROM appointment;')
            assert {row[0] for row in cur.fetchall()} == {appt_a.id}
            cur.execute('SELECT count(*) FROM admission;')
            assert cur.fetchone()[0] == 1
