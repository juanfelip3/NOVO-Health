from datetime import date

import pytest
from django.db import DatabaseError, connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from audit.models import AuditEvent
from events.models import OutboxEvent
from patients.models import Patient
from practitioners.models import Practitioner, PractitionerService, Service
from scheduling.models import Admission
from tenants.models import Branch, Tenant
from terminology.models import CatalogItem, CatalogRelease

from .models import (
    ClinicalAmendment,
    ClinicalNote,
    ClinicalTemplate,
    Diagnosis,
    Encounter,
    EncounterSnapshot,
    MedicalRecord,
    Observation,
)


def _setup_clinical_env(tmp_path, settings):
    settings.PRIVATE_STORAGE_ROOT = str(tmp_path / 'clinical_storage')

    tenant_a = Tenant.objects.create(legal_name='IPS Caribe Clínica', tax_id='900600001-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andes Clínica', tax_id='900600002-2')
    branch_a = Branch.objects.create(
        tenant=tenant_a, name='Sede Norte', municipality_code='08001'
    )
    branch_a2 = Branch.objects.create(
        tenant=tenant_a, name='Sede Sur', municipality_code='08001'
    )

    # Usuarios y roles
    medico_user = User.objects.create_user(email='dr.clinica@caribe.co', password='ClaveSegura!2026')
    admin_user = User.objects.create_user(email='admin.clinica@caribe.co', password='ClaveSegura!2026')

    role_medico = Role.objects.create(
        tenant=tenant_a,
        name='Médico',
        permissions=[
            'patients.view',
            'patients.record.view',
            'core.catalog.view',
            'core.practitioner.view',
            'scheduling.view',
            'clinical.encounter.view',
            'clinical.encounter.manage',
            'core.document.view',
        ],
    )
    role_admin = Role.objects.create(
        tenant=tenant_a,
        name='Administrador IPS',
        permissions=['core.branch.view', 'core.role.view'],
    )

    mem_med = Membership.objects.create(tenant=tenant_a, user=medico_user)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_med, role=role_medico)

    mem_adm = Membership.objects.create(tenant=tenant_a, user=admin_user)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_adm, role=role_admin)

    practitioner = Practitioner.objects.create(
        tenant=tenant_a,
        membership=mem_med,
        id_type='CC',
        id_number='90011223',
        display_name='Dra. Elena Clínica',
        specialty_code='MG',
    )
    service = Service.objects.create(
        tenant=tenant_a,
        branch=branch_a,
        name='Consulta Medicina General',
        service_code='MG-CLN',
        modality_code='intramural',
    )
    PractitionerService.objects.create(
        tenant=tenant_a,
        practitioner=practitioner,
        service=service,
        valid_from=date(2026, 1, 1),
    )

    patient_a = Patient.objects.create(
        tenant=tenant_a, given_names='Lucía', family_names='Clínica Demo'
    )
    patient_b = Patient.objects.create(
        tenant=tenant_a, given_names='Pedro', family_names='Otro Paciente'
    )
    admission_a = Admission.objects.create(
        tenant=tenant_a,
        patient=patient_a,
        branch=branch_a,
        coverage_status=Admission.CoverageStatus.VERIFIED,
    )
    admission_b = Admission.objects.create(
        tenant=tenant_a,
        patient=patient_b,
        branch=branch_a,
        coverage_status=Admission.CoverageStatus.UNKNOWN,
    )

    template = ClinicalTemplate.objects.create(
        tenant=tenant_a,
        specialty_code='MG',
        name='Nota Consulta General',
        version=1,
        schema={'required': ['motivo_consulta', 'plan']},
        status=ClinicalTemplate.Status.APPROVED,
    )

    cie_release = CatalogRelease.objects.create(
        catalog_key='CIE10',
        version='2026-test',
        valid_from=date(2026, 1, 1),
        source_url='https://example.org/cie10',
        sha256='a' * 64,
        status=CatalogRelease.Status.DRAFT,
    )
    cie_item = CatalogItem.objects.create(
        release=cie_release,
        code='I10',
        label='Hipertensión esencial (primaria)',
    )
    cie_item_2 = CatalogItem.objects.create(
        release=cie_release,
        code='E119',
        label='Diabetes mellitus tipo 2 sin complicaciones',
    )
    cie_release.status = CatalogRelease.Status.APPROVED
    cie_release.save()

    cups_release = CatalogRelease.objects.create(
        catalog_key='CUPS',
        version='2026-test',
        valid_from=date(2026, 1, 1),
        source_url='https://example.org/cups',
        sha256='b' * 64,
        status=CatalogRelease.Status.DRAFT,
    )
    cups_item = CatalogItem.objects.create(
        release=cups_release,
        code='890201',
        label='Consulta de primera vez por medicina general',
    )
    cups_release.status = CatalogRelease.Status.APPROVED
    cups_release.save()

    client_med = APIClient()
    assert (
        client_med.post(
            '/api/v1/auth/login/',
            {'email': 'dr.clinica@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        ).status_code
        == 200
    )

    client_adm = APIClient()
    assert (
        client_adm.post(
            '/api/v1/auth/login/',
            {'email': 'admin.clinica@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        ).status_code
        == 200
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'branch_a': branch_a,
        'branch_a2': branch_a2,
        'mem_med': mem_med,
        'practitioner': practitioner,
        'service': service,
        'patient_a': patient_a,
        'patient_b': patient_b,
        'admission_a': admission_a,
        'admission_b': admission_b,
        'template': template,
        'cie_item': cie_item,
        'cie_item_2': cie_item_2,
        'cups_item': cups_item,
        'client_med': client_med,
        'client_adm': client_adm,
    }


@pytest.mark.django_db
class TestClinicalWorkflowAndIntegrity:
    def test_encounter_closure_snapshot_immutability_and_amendments(self, tmp_path, settings):
        env = _setup_clinical_env(tmp_path, settings)
        client = env['client_med']

        # Separación de deberes: administrador sin permiso clínico es denegado (403)
        assert env['client_adm'].get('/api/v1/encounters/').status_code == 403

        # DB-06: rechazar admisión de otro paciente al abrir atención
        bad_open = client.post(
            '/api/v1/encounters/',
            {
                'patient': str(env['patient_a'].id),
                'admission': str(env['admission_b'].id),
                'practitioner': str(env['practitioner'].id),
                'service': str(env['service'].id),
            },
            format='json',
        )
        assert bad_open.status_code == 400

        # Abrir atención válida (crea MedicalRecord automáticamente)
        opened = client.post(
            '/api/v1/encounters/',
            {
                'patient': str(env['patient_a'].id),
                'admission': str(env['admission_a'].id),
                'practitioner': str(env['practitioner'].id),
                'service': str(env['service'].id),
                'clinical_context': {'origin': 'ambulatoria'},
            },
            format='json',
        )
        assert opened.status_code == 201, opened.data
        enc_id = opened.data['id']
        record_id = opened.data['record']
        assert MedicalRecord.objects.filter(id=record_id, patient=env['patient_a']).exists()

        # No permite cerrar sin notas ni diagnóstico principal
        assert client.post(f'/api/v1/encounters/{enc_id}/close/', {}, format='json').status_code == 400

        # Registrar nota incompleta (falta campo requerido 'plan')
        note_res = client.post(
            '/api/v1/clinical-notes/',
            {
                'encounter': enc_id,
                'template': str(env['template'].id),
                'author': str(env['practitioner'].id),
                'note_type': 'anamnesis',
                'content': {'motivo_consulta': 'Control de presión arterial'},
            },
            format='json',
        )
        assert note_res.status_code == 201
        note_id = note_res.data['id']

        # DB-29: usar código CUPS como diagnóstico debe ser rechazado
        bad_dx = client.post(
            '/api/v1/diagnoses/',
            {
                'encounter': enc_id,
                'code': str(env['cups_item'].id),
                'diagnosis_role': 'primary',
                'author': str(env['practitioner'].id),
            },
            format='json',
        )
        assert bad_dx.status_code == 400

        # Registrar diagnóstico principal CIE-10 válido
        dx_res = client.post(
            '/api/v1/diagnoses/',
            {
                'encounter': enc_id,
                'code': str(env['cie_item'].id),
                'diagnosis_role': 'primary',
                'diagnosis_type': 'confirmed_new',
                'author': str(env['practitioner'].id),
            },
            format='json',
        )
        assert dx_res.status_code == 201
        dx_id = dx_res.data['id']

        # No permitir dos diagnósticos principales en la misma atención
        dup_primary = client.post(
            '/api/v1/diagnoses/',
            {
                'encounter': enc_id,
                'code': str(env['cie_item_2'].id),
                'diagnosis_role': 'primary',
                'author': str(env['practitioner'].id),
            },
            format='json',
        )
        assert dup_primary.status_code == 400

        # Registrar observación (signo vital) y antecedente
        obs_res = client.post(
            '/api/v1/observations/',
            {
                'encounter': enc_id,
                'local_code': 'BP_SYSTOLIC',
                'value_numeric': '122.000000',
                'unit_code': 'mmHg',
                'author': str(env['practitioner'].id),
            },
            format='json',
        )
        assert obs_res.status_code == 201
        obs_id = obs_res.data['id']

        hist_res = client.post(
            '/api/v1/clinical-history/',
            {
                'record': record_id,
                'encounter': enc_id,
                'category': 'allergy',
                'description': 'Alergia a penicilina (sintético)',
                'status': 'active',
                'recorded_by': str(env['practitioner'].id),
            },
            format='json',
        )
        assert hist_res.status_code == 201

        # Cierre falla porque a la nota le falta el campo obligatorio 'plan' de la plantilla
        assert client.post(f'/api/v1/encounters/{enc_id}/close/', {}, format='json').status_code == 400

        # Completar nota borrador
        patch_note = client.patch(
            f'/api/v1/clinical-notes/{note_id}/',
            {
                'content': {
                    'motivo_consulta': 'Control de presión arterial',
                    'plan': 'Continuar tratamiento y control en 30 días',
                }
            },
            format='json',
        )
        assert patch_note.status_code == 200

        # Conflicto de versión optimista al cerrar (409)
        stale_close = client.post(
            f'/api/v1/encounters/{enc_id}/close/',
            {'expected_version': 99},
            format='json',
        )
        assert stale_close.status_code == 409

        # Cierre atómico exitoso -> genera snapshot v1 + documento SHA-256 + auditoría + outbox
        closed = client.post(
            f'/api/v1/encounters/{enc_id}/close/',
            {'expected_version': 1},
            format='json',
        )
        assert closed.status_code == 200, closed.data
        assert closed.data['encounter']['status'] == 'closed'
        assert closed.data['snapshot']['version'] == 1
        assert len(closed.data['snapshot']['document_sha256']) == 64
        snap_v1_id = closed.data['snapshot']['id']

        assert AuditEvent.objects.filter(
            tenant=env['tenant_a'], action='encounter.close', target_id=enc_id
        ).exists()
        assert OutboxEvent.objects.filter(
            tenant=env['tenant_a'], event_type='clinical.encounter.closed', aggregate_id=enc_id
        ).exists()

        # DB-07: bloquear modificaciones tras cierre en nota, diagnóstico y observación
        assert (
            client.patch(
                f'/api/v1/clinical-notes/{note_id}/',
                {'content': {'motivo_consulta': 'Alterado', 'plan': 'Alterado'}},
                format='json',
            ).status_code
            == 400
        )
        assert (
            client.patch(
                f'/api/v1/diagnoses/{dx_id}/',
                {'diagnosis_role': 'related'},
                format='json',
            ).status_code
            == 400
        )
        assert client.delete(f'/api/v1/diagnoses/{dx_id}/').status_code == 400
        assert client.delete(f'/api/v1/observations/{obs_id}/').status_code == 400

        # DB-08: adenda autorizada conserva original y crea snapshot v2 encadenado
        amend_res = client.post(
            '/api/v1/clinical-amendments/',
            {
                'note': note_id,
                'author': str(env['practitioner'].id),
                'reason': 'Complemento de signos de alarma explicados al paciente.',
                'content': {'complemento': 'Acudir a urgencias ante cefalea intensa.'},
            },
            format='json',
        )
        assert amend_res.status_code == 201, amend_res.data
        assert amend_res.data['snapshot']['version'] == 2
        assert str(amend_res.data['snapshot']['previous']) == str(snap_v1_id)
        assert ClinicalNote.objects.get(id=note_id).content['plan'] == (
            'Continuar tratamiento y control en 30 días'
        )

        # DB-08 prueba negativa: adenda que apunta a un snapshot de OTRA atención es rechazada
        enc2 = client.post(
            '/api/v1/encounters/',
            {
                'patient': str(env['patient_b'].id),
                'practitioner': str(env['practitioner'].id),
                'service': str(env['service'].id),
            },
            format='json',
        )
        assert enc2.status_code == 201
        enc2_id = enc2.data['id']
        note2 = client.post(
            '/api/v1/clinical-notes/',
            {
                'encounter': enc2_id,
                'template': str(env['template'].id),
                'author': str(env['practitioner'].id),
                'note_type': 'anamnesis',
                'content': {'motivo_consulta': 'Control 2', 'plan': 'Plan 2'},
            },
            format='json',
        )
        assert note2.status_code == 201
        assert (
            client.post(
                '/api/v1/diagnoses/',
                {
                    'encounter': enc2_id,
                    'code': str(env['cie_item'].id),
                    'diagnosis_role': 'primary',
                    'author': str(env['practitioner'].id),
                },
                format='json',
            ).status_code
            == 201
        )
        assert client.post(f'/api/v1/encounters/{enc2_id}/close/', {}, format='json').status_code == 200

        bad_amend = client.post(
            '/api/v1/clinical-amendments/',
            {
                'note': note2.data['id'],
                'author': str(env['practitioner'].id),
                'reason': 'Intento cruzado de snapshot',
                'content': {'texto': 'inválido'},
                'snapshot': snap_v1_id,
            },
            format='json',
        )
        assert bad_amend.status_code == 400


@pytest.mark.django_db(transaction=True)
class TestClinicalPostgresTriggersAndRls:
    def test_postgres_immutability_triggers_and_rls(self, tmp_path, settings):
        if connection.vendor != 'postgresql':
            pytest.skip('Solo aplica en PostgreSQL')

        env = _setup_clinical_env(tmp_path, settings)
        client = env['client_med']

        opened = client.post(
            '/api/v1/encounters/',
            {
                'patient': str(env['patient_a'].id),
                'practitioner': str(env['practitioner'].id),
                'service': str(env['service'].id),
            },
            format='json',
        )
        enc_id = opened.data['id']
        note = client.post(
            '/api/v1/clinical-notes/',
            {
                'encounter': enc_id,
                'template': str(env['template'].id),
                'author': str(env['practitioner'].id),
                'note_type': 'anamnesis',
                'content': {'motivo_consulta': 'Trigger test', 'plan': 'Plan'},
            },
            format='json',
        ).data
        dx = client.post(
            '/api/v1/diagnoses/',
            {
                'encounter': enc_id,
                'code': str(env['cie_item'].id),
                'diagnosis_role': 'primary',
                'author': str(env['practitioner'].id),
            },
            format='json',
        ).data
        closed = client.post(f'/api/v1/encounters/{enc_id}/close/', {}, format='json').data
        snap_id = closed['snapshot']['id']

        amend = client.post(
            '/api/v1/clinical-amendments/',
            {
                'note': note['id'],
                'author': str(env['practitioner'].id),
                'reason': 'Prueba trigger',
                'content': {'ok': True},
            },
            format='json',
        ).data['amendment']

        # Triggers SQL bloquean UPDATE/DELETE directo sobre registros definitivos
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE encounter_snapshot SET schema_version = 'tampered' WHERE id = %s;",
                [snap_id],
            )

        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('DELETE FROM clinical_amendment WHERE id = %s;', [amend['id']])

        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE clinical_note SET content = '{}'::jsonb WHERE id = %s;",
                [note['id']],
            )

        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('DELETE FROM diagnosis WHERE id = %s;', [dx['id']])

        # RLS con rol runtime novo_health_app
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = 'novo_health_app';")
            has_runtime_role = cursor.fetchone() is not None
        if not has_runtime_role:
            pytest.skip('Rol runtime novo_health_app no existe')

        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('SET LOCAL ROLE novo_health_app;')
            cursor.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);", [str(env['tenant_b'].id)]
            )
            cursor.execute('SELECT COUNT(*) FROM encounter;')
            assert cursor.fetchone()[0] == 0
            cursor.execute('SELECT COUNT(*) FROM encounter_snapshot;')
            assert cursor.fetchone()[0] == 0

            cursor.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);", [str(env['tenant_a'].id)]
            )
            cursor.execute('SELECT COUNT(*) FROM encounter;')
            assert cursor.fetchone()[0] == 1
            cursor.execute('SELECT COUNT(*) FROM encounter_snapshot;')
            assert cursor.fetchone()[0] == 2
            cursor.execute('SELECT COUNT(*) FROM clinical_amendment;')
            assert cursor.fetchone()[0] == 1
            cursor.execute('SELECT COUNT(*) FROM observation;')
            assert cursor.fetchone()[0] == 0
            assert ClinicalAmendment.objects.count() == 1
            assert EncounterSnapshot.objects.count() == 2
            assert Encounter.objects.count() == 1
            assert Diagnosis.objects.count() == 1
            assert Observation.objects.count() == 0
