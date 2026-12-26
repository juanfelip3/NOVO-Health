from datetime import date
from decimal import Decimal

import pytest
from django.db import connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from billing.models import Invoice, InvoiceItem
from billing.services import issue_invoice
from clinical.models import Encounter, MedicalRecord
from orders.models import SourceSystem
from patients.models import Patient, Payer
from practitioners.models import Practitioner, Service
from tenants.models import Branch, Tenant
from terminology.models import CatalogItem, CatalogRelease

from .models import (
    IntegrationConfig,
    IntegrationOperation,
    RdaDocument,
    RegulatoryRelease,
    RipsDocument,
    ValidationRun,
)


def _setup_regulatory_env(tmp_path, settings):
    settings.PRIVATE_STORAGE_ROOT = str(tmp_path / 'regulatory_storage')

    tenant_a = Tenant.objects.create(legal_name='IPS Caribe Reg', tax_id='900900001-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andes Reg', tax_id='900900002-2')
    branch_a = Branch.objects.create(tenant=tenant_a, name='Sede Norte', municipality_code='08001')

    user_reg = User.objects.create_user(email='reg@caribe.co', password='ClaveSegura!2026')
    role_reg = Role.objects.create(
        tenant=tenant_a,
        name='Regulación e Interoperabilidad Test',
        permissions=[
            'patients.view',
            'billing.view',
            'billing.manage',
            'rips.manage',
            'interoperability.manage',
            'clinical.encounter.view',
            'core.document.view',
        ],
    )
    mem_reg = Membership.objects.create(tenant=tenant_a, user=user_reg)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_reg, role=role_reg)

    payer = Payer.objects.create(tenant=tenant_a, name='EPS Reg', payer_code='EPS-REG-01')
    patient_a = Patient.objects.create(tenant=tenant_a, given_names='Elena', family_names='Reg A')
    patient_b = Patient.objects.create(tenant=tenant_a, given_names='Camilo', family_names='Reg B')
    rec_a = MedicalRecord.objects.create(tenant=tenant_a, patient=patient_a, record_number='HC-REG-01')

    prac = Practitioner.objects.create(
        tenant=tenant_a, id_type='CC', id_number='70011223', display_name='Dr. Reg'
    )
    srv = Service.objects.create(
        tenant=tenant_a, branch=branch_a, name='Consulta', service_code='MG-REG', modality_code='intramural'
    )
    enc_a = Encounter.objects.create(
        tenant=tenant_a, record=rec_a, patient=patient_a, practitioner=prac, service=srv
    )

    cups_rel = CatalogRelease.objects.create(
        catalog_key='CUPS',
        version='2026-reg-test',
        valid_from=date(2026, 1, 1),
        source_url='https://example.org/cups',
        sha256='f' * 64,
        status=CatalogRelease.Status.DRAFT,
    )
    cups_item = CatalogItem.objects.create(release=cups_rel, code='890201', label='Consulta general')
    cups_rel.status = CatalogRelease.Status.APPROVED
    cups_rel.save()

    inv = Invoice.objects.create(tenant=tenant_a, payer=payer, currency='COP')
    InvoiceItem.objects.create(
        tenant=tenant_a,
        invoice=inv,
        code=cups_item,
        quantity=Decimal(1),
        unit_code='SESION',
        unit_price=Decimal('70000.0000'),
        patient=patient_a,
    )
    issued_inv, _ = issue_invoice(invoice=inv, actor_membership=mem_reg)

    rips_rel = RegulatoryRelease.objects.create(
        standard=RegulatoryRelease.Standard.RIPS,
        version='2026-rips-test',
        norm_ref='Res 948',
        effective_from=date(2026, 1, 1),
        status=RegulatoryRelease.Status.APPROVED,
    )
    fhir_rel = RegulatoryRelease.objects.create(
        standard=RegulatoryRelease.Standard.FHIR,
        version='2026-fhir-test',
        norm_ref='IHCE RDA',
        effective_from=date(2026, 1, 1),
        status=RegulatoryRelease.Status.APPROVED,
    )
    source_gov = SourceSystem.objects.create(
        tenant=tenant_a,
        name='MUV Sandbox',
        source_type=SourceSystem.SourceType.GOVERNMENT,
        external_namespace='gov.muv.test',
    )

    client = APIClient()
    assert (
        client.post(
            '/api/v1/auth/login/',
            {'email': 'reg@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        ).status_code
        == 200
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'patient_a': patient_a,
        'patient_b': patient_b,
        'enc_a': enc_a,
        'issued_inv': issued_inv,
        'rips_rel': rips_rel,
        'fhir_rel': fhir_rel,
        'source_gov': source_gov,
        'client': client,
    }


@pytest.mark.django_db
class TestRegulatoryIntegrityRules:
    def test_rips_rda_validation_runs_and_idempotency(self, tmp_path, settings):
        env = _setup_regulatory_env(tmp_path, settings)
        client = env['client']

        # Seguridad IntegrationConfig: rechazar HTTP plano y secreto en texto plano
        bad_cfg = client.post(
            '/api/v1/integration-configs/',
            {
                'source': str(env['source_gov'].id),
                'environment': 'sandbox',
                'adapter_key': 'muv_test',
                'endpoint_ref': 'http://insecure.local/muv',
                'secret_ref': 'raw-token-not-allowed',
            },
            format='json',
        )
        assert bad_cfg.status_code == 400

        cfg_res = client.post(
            '/api/v1/integration-configs/',
            {
                'source': str(env['source_gov'].id),
                'environment': 'sandbox',
                'adapter_key': 'muv_test',
                'endpoint_ref': 'https://sandbox.muv.example.co/api',
                'secret_ref': 'env://MUV_SANDBOX_KEY',
            },
            format='json',
        )
        assert cfg_res.status_code == 201
        cfg_id = cfg_res.data['id']

        # DB-17: generar RIPS conceptual y prevalidar (pasa sin hallazgos pero guarda ValidationRun!)
        rips_res = client.post(
            '/api/v1/rips-documents/',
            {'invoice': str(env['issued_inv'].id), 'release': str(env['rips_rel'].id)},
            format='json',
        )
        assert rips_res.status_code == 201
        rips_id = rips_res.data['id']

        preval_rips = client.post(f'/api/v1/rips-documents/{rips_id}/prevalidate/', {}, format='json')
        assert preval_rips.status_code == 200
        assert preval_rips.data['status'] == 'passed'
        assert ValidationRun.objects.filter(rips_id=rips_id, status='passed').exists()

        # DB-25: operación idempotente y bloqueo de reenvío duplicado o uncertain
        op_res = client.post(
            '/api/v1/integration-operations/',
            {
                'config': cfg_id,
                'operation_type': 'rips.submit',
                'idempotency_key': f'submit-{rips_id}',
            },
            format='json',
        )
        assert op_res.status_code == 201
        op_id = op_res.data['id']

        dup_op = client.post(
            '/api/v1/integration-operations/',
            {
                'config': cfg_id,
                'operation_type': 'rips.submit',
                'idempotency_key': f'submit-{rips_id}',
            },
            format='json',
        )
        assert dup_op.status_code == 409

        # DB-17 negativa: rechazar CUV fabricado sin respuesta oficial validada
        fake_cuv = client.post(
            '/api/v1/rips-submissions/',
            {
                'rips': rips_id,
                'operation': op_id,
                'cuv': 'CUV-FABRICADO-LOCAL-999',
                'status': 'validated',
            },
            format='json',
        )
        assert fake_cuv.status_code == 400

        # DB-18 negativa: RDA de paciente B con atención de paciente A -> rechazo (400)
        bad_rda = client.post(
            '/api/v1/rda-documents/',
            {
                'patient': str(env['patient_b'].id),
                'encounter': str(env['enc_a'].id),
                'release': str(env['fhir_rel'].id),
                'kind': 'outpatient',
            },
            format='json',
        )
        assert bad_rda.status_code == 400

        # RDA válido + prevalidación detecta que atención aún no está cerrada
        rda_res = client.post(
            '/api/v1/rda-documents/',
            {
                'patient': str(env['patient_a'].id),
                'encounter': str(env['enc_a'].id),
                'release': str(env['fhir_rel'].id),
                'kind': 'outpatient',
            },
            format='json',
        )
        assert rda_res.status_code == 201
        rda_id = rda_res.data['id']

        preval_rda = client.post(f'/api/v1/rda-documents/{rda_id}/prevalidate/', {}, format='json')
        assert preval_rda.status_code == 200
        assert preval_rda.data['status'] == 'rejected'
        assert any(r['rule_code'] == 'RDA_ENC_NOT_CLOSED' for r in preval_rda.data['results'])

        # DB-19 negativa: ValidationRun con RIPS y RDA simultáneos o sin artefacto -> rechazo
        both_artifacts = client.post(
            '/api/v1/validation-runs/',
            {
                'rips': rips_id,
                'rda': rda_id,
                'release': str(env['rips_rel'].id),
                'origin': 'local',
            },
            format='json',
        )
        assert both_artifacts.status_code == 400

        no_artifacts = client.post(
            '/api/v1/validation-runs/',
            {'release': str(env['rips_rel'].id), 'origin': 'local'},
            format='json',
        )
        assert no_artifacts.status_code == 400


@pytest.mark.django_db(transaction=True)
class TestRegulatoryPostgresRls:
    def test_postgres_rls_isolation(self, tmp_path, settings):
        if connection.vendor != 'postgresql':
            pytest.skip('Solo aplica en PostgreSQL')

        env = _setup_regulatory_env(tmp_path, settings)
        client = env['client']

        assert (
            client.post(
                '/api/v1/rips-documents/',
                {'invoice': str(env['issued_inv'].id), 'release': str(env['rips_rel'].id)},
                format='json',
            ).status_code
            == 201
        )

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
            cursor.execute('SELECT COUNT(*) FROM rips_document;')
            assert cursor.fetchone()[0] == 0

            cursor.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);", [str(env['tenant_a'].id)]
            )
            cursor.execute('SELECT COUNT(*) FROM rips_document;')
            assert cursor.fetchone()[0] == 1
            assert RipsDocument.objects.count() == 1
            assert RdaDocument.objects.count() == 0
            assert IntegrationConfig.objects.count() == 0
            assert IntegrationOperation.objects.count() == 0
