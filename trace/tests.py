from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.db import connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from billing.models import Contract, Invoice, InvoiceItem
from clinical.models import Encounter, MedicalRecord
from orders.models import MedicalOrder, OrderItem, ServiceDelivery, SourceSystem
from patients.models import Patient, Payer
from practitioners.models import Practitioner, Service
from regulatory.models import RegulatoryRelease, ValidationRule
from tenants.models import Branch, Tenant
from terminology.models import CatalogItem, CatalogRelease

from .models import CareAlert, CareJourney, CareRequirement, MetricSnapshot, Reconciliation


def _setup_trace_env():
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe Trace', tax_id='901000001-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andes Trace', tax_id='901000002-2')
    branch_a = Branch.objects.create(tenant=tenant_a, name='Sede Norte', municipality_code='08001')

    user_trc = User.objects.create_user(email='trace@caribe.co', password='ClaveSegura!2026')
    role_trc = Role.objects.create(
        tenant=tenant_a,
        name='Gestor Trace e Integrity Test',
        permissions=[
            'patients.view',
            'billing.view',
            'trace.view',
            'trace.alert.manage',
            'integrity.view',
            'integrity.manage',
            'analytics.view',
        ],
    )
    mem_trc = Membership.objects.create(tenant=tenant_a, user=user_trc)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_trc, role=role_trc)

    patient_a = Patient.objects.create(tenant=tenant_a, given_names='Sofía', family_names='Trace A')
    patient_b = Patient.objects.create(tenant=tenant_a, given_names='Diego', family_names='Trace B')
    rec_a = MedicalRecord.objects.create(tenant=tenant_a, patient=patient_a, record_number='HC-TRC-01')

    prac = Practitioner.objects.create(
        tenant=tenant_a, id_type='CC', id_number='60011223', display_name='Dr. Trace'
    )
    srv = Service.objects.create(
        tenant=tenant_a, branch=branch_a, name='Terapia', service_code='TER-01', modality_code='intramural'
    )
    enc_a = Encounter.objects.create(
        tenant=tenant_a, record=rec_a, patient=patient_a, practitioner=prac, service=srv
    )

    cups_rel = CatalogRelease.objects.create(
        catalog_key='CUPS',
        version='2026-trc-test',
        valid_from=date(2026, 1, 1),
        source_url='https://example.org/cups',
        sha256='1' * 64,
        status=CatalogRelease.Status.DRAFT,
    )
    cups_item = CatalogItem.objects.create(release=cups_rel, code='931000', label='Sesión terapia')
    cups_rel.status = CatalogRelease.Status.APPROVED
    cups_rel.save()

    order = MedicalOrder.objects.create(tenant=tenant_a, encounter=enc_a, author=prac)
    order_item = OrderItem.objects.create(
        tenant=tenant_a,
        order=order,
        code=cups_item,
        kind=OrderItem.Kind.SERVICE,
        quantity=Decimal(12),
        unit_code='SESION',
    )
    source = SourceSystem.objects.create(
        tenant=tenant_a,
        name='HIS Interno',
        source_type=SourceSystem.SourceType.INTERNAL,
        external_namespace='his.trc.internal',
    )
    deliv_a = ServiceDelivery.objects.create(
        tenant=tenant_a,
        patient=patient_a,
        order_item=order_item,
        code=cups_item,
        quantity=Decimal(5),
        unit_code='SESION',
        source=source,
        status=ServiceDelivery.Status.CONFIRMED,
    )
    deliv_b = ServiceDelivery.objects.create(
        tenant=tenant_a,
        patient=patient_b,
        code=cups_item,
        quantity=Decimal(5),
        unit_code='SESION',
        source=source,
        status=ServiceDelivery.Status.CONFIRMED,
    )

    payer = Payer.objects.create(tenant=tenant_a, name='EPS Trace', payer_code='EPS-TRC-01')
    contract_event = Contract.objects.create(
        tenant=tenant_a,
        payer=payer,
        reference='CTR-TRC-EVENT',
        modality=Contract.Modality.EVENT,
        valid_from=date(2026, 1, 1),
    )
    contract_other = Contract.objects.create(
        tenant=tenant_a,
        payer=payer,
        reference='CTR-TRC-CAP',
        modality=Contract.Modality.OTHER,
        valid_from=date(2026, 1, 1),
    )
    inv_event = Invoice.objects.create(
        tenant=tenant_a, payer=payer, contract=contract_event, currency='COP'
    )
    inv_item_8 = InvoiceItem.objects.create(
        tenant=tenant_a,
        invoice=inv_event,
        code=cups_item,
        quantity=Decimal(8),
        unit_code='SESION',
        unit_price=Decimal('40000.0000'),
        patient=patient_a,
    )
    inv_other = Invoice.objects.create(
        tenant=tenant_a, payer=payer, contract=contract_other, currency='COP'
    )
    inv_item_cap = InvoiceItem.objects.create(
        tenant=tenant_a,
        invoice=inv_other,
        code=cups_item,
        quantity=Decimal(8),
        unit_code='SESION',
        unit_price=Decimal('40000.0000'),
        patient=patient_a,
    )

    trc_rel = RegulatoryRelease.objects.create(
        standard=RegulatoryRelease.Standard.TRACE,
        version='2026-trc-rule',
        norm_ref='Integrity v0.2',
        effective_from=date(2026, 1, 1),
        status=RegulatoryRelease.Status.DRAFT,
    )
    rule = ValidationRule.objects.create(
        release=trc_rel,
        rule_code='TRC_DIFF_CHECK',
        origin=ValidationRule.Origin.INTERNAL,
        severity=ValidationRule.Severity.WARNING,
        description='Compara 12 ordenadas, 5 prestadas y 8 facturadas.',
    )
    trc_rel.status = RegulatoryRelease.Status.APPROVED
    trc_rel.save()

    client = APIClient()
    assert (
        client.post(
            '/api/v1/auth/login/',
            {'email': 'trace@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        ).status_code
        == 200
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'mem_trc': mem_trc,
        'patient_a': patient_a,
        'enc_a': enc_a,
        'order_item': order_item,
        'source': source,
        'deliv_a': deliv_a,
        'deliv_b': deliv_b,
        'inv_item_8': inv_item_8,
        'inv_item_cap': inv_item_cap,
        'rule': rule,
        'client': client,
    }


@pytest.mark.django_db
class TestTraceIntegrityAndMetrics:
    def test_synthetic_12_5_8_coverage_alerts_and_metrics(self):
        env = _setup_trace_env()
        client = env['client']

        # Crear journey + requisito (12 sesiones, inicialmente cobertura partial -> unknown!)
        jrn = client.post(
            '/api/v1/care-journeys/',
            {
                'patient': str(env['patient_a'].id),
                'encounter': str(env['enc_a'].id),
                'title': 'Rehabilitación 12 sesiones',
            },
            format='json',
        )
        assert jrn.status_code == 201
        jrn_id = jrn.data['id']

        req_res = client.post(
            '/api/v1/care-requirements/',
            {
                'journey': jrn_id,
                'order_item': str(env['order_item'].id),
                'expected_quantity': '12',
                'unit_code': 'SESION',
                'coverage_status': 'partial',
            },
            format='json',
        )
        assert req_res.status_code == 201
        req_id = req_res.data['id']
        # DB-21: cobertura parcial => status unknown (no concluir incumplimiento)
        assert req_res.data['status'] == 'unknown'

        # DB-20 negativa: evidencia de otro paciente rechazada (400)
        assert (
            client.post(
                '/api/v1/care-requirement-evidences/',
                {
                    'requirement': req_id,
                    'service_delivery': str(env['deliv_b'].id),
                    'quantity': '5',
                    'unit_code': 'SESION',
                },
                format='json',
            ).status_code
            == 400
        )

        # DB-20 positiva + control de doble asignación (5 de 5 OK, +1 más -> 409)
        ev_ok = client.post(
            '/api/v1/care-requirement-evidences/',
            {
                'requirement': req_id,
                'service_delivery': str(env['deliv_a'].id),
                'quantity': '5',
                'unit_code': 'SESION',
            },
            format='json',
        )
        assert ev_ok.status_code == 201

        ev_over = client.post(
            '/api/v1/care-requirement-evidences/',
            {
                'requirement': req_id,
                'service_delivery': str(env['deliv_a'].id),
                'quantity': '1',
                'unit_code': 'SESION',
            },
            format='json',
        )
        assert ev_over.status_code == 409

        # Cobertura parcial -> DB-21/22 conciliación debe ser insufficient (no concluyente), sin alerta!
        cov_partial = client.post(
            '/api/v1/source-coverages/',
            {
                'source': str(env['source'].id),
                'data_kind': 'delivery',
                'period_start': datetime(2026, 12, 1, tzinfo=UTC).isoformat(),
                'period_end': datetime(2026, 12, 31, tzinfo=UTC).isoformat(),
                'coverage_status': 'partial',
            },
            format='json',
        ).data['id']

        rec_partial = client.post(
            '/api/v1/reconciliations/',
            {
                'requirement': req_id,
                'invoice_item': str(env['inv_item_8'].id),
                'rule': str(env['rule'].id),
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
                'coverage': cov_partial,
            },
            format='json',
        )
        assert rec_partial.status_code == 201
        assert rec_partial.data['reconciliation']['status'] == 'insufficient'
        assert rec_partial.data['alert'] is None

        # DB-22: modalidad no comparable (other/capitada) -> not_applicable
        cov_complete = client.post(
            '/api/v1/source-coverages/',
            {
                'source': str(env['source'].id),
                'data_kind': 'delivery',
                'period_start': datetime(2026, 12, 1, tzinfo=UTC).isoformat(),
                'period_end': datetime(2026, 12, 31, tzinfo=UTC).isoformat(),
                'coverage_status': 'complete',
            },
            format='json',
        ).data['id']

        assert (
            client.patch(
                f'/api/v1/care-requirements/{req_id}/',
                {'coverage_status': 'complete'},
                format='json',
            ).status_code
            == 200
        )

        rec_cap = client.post(
            '/api/v1/reconciliations/',
            {
                'requirement': req_id,
                'invoice_item': str(env['inv_item_cap'].id),
                'rule': str(env['rule'].id),
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
                'coverage': cov_complete,
            },
            format='json',
        )
        assert rec_cap.status_code == 201
        assert rec_cap.data['reconciliation']['status'] == 'not_applicable'

        # Cobertura completa + modalidad por evento: 5 observadas vs 8 facturadas -> discrepancy + 1 alerta
        rec_diff = client.post(
            '/api/v1/reconciliations/',
            {
                'requirement': req_id,
                'invoice_item': str(env['inv_item_8'].id),
                'rule': str(env['rule'].id),
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
                'coverage': cov_complete,
                'supersedes': rec_partial.data['reconciliation']['id'],
            },
            format='json',
        )
        assert rec_diff.status_code == 201
        assert rec_diff.data['reconciliation']['status'] == 'discrepancy'
        assert rec_diff.data['alert'] is not None
        alert_id = rec_diff.data['alert']['id']

        # DB-23: re-evaluación repetida NO crea alerta duplicada (mismo fingerprint abierto)
        rec_diff_2 = client.post(
            '/api/v1/reconciliations/',
            {
                'requirement': req_id,
                'invoice_item': str(env['inv_item_8'].id),
                'rule': str(env['rule'].id),
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
                'coverage': cov_complete,
                'supersedes': rec_diff.data['reconciliation']['id'],
            },
            format='json',
        )
        assert rec_diff_2.status_code == 201
        assert CareAlert.objects.filter(tenant=env['tenant_a']).count() == 1

        # DB-23: cerrar alerta exige acción y motivo; no altera prestaciones
        assert (
            client.post(
                f'/api/v1/care-alerts/{alert_id}/act/',
                {'action_type': 'resolve', 'reason': ''},
                format='json',
            ).status_code
            == 400
        )
        resolved = client.post(
            f'/api/v1/care-alerts/{alert_id}/act/',
            {
                'action_type': 'resolve',
                'reason': 'Conciliado con soporte adicional y nota crédito solicitada.',
            },
            format='json',
        )
        assert resolved.status_code == 200
        assert resolved.data['alert']['status'] == 'resolved'

        # DB-30: denominador cero = ratio None; grupo pequeño (<5) = suppressed=True y ratio None
        m_zero = client.post(
            '/api/v1/metric-snapshots/',
            {
                'metric_key': 'continuity_rate',
                'metric_version': 1,
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
                'numerator': '0',
                'denominator': '0',
                'unknown_count': 4,
            },
            format='json',
        )
        assert m_zero.status_code == 201
        assert m_zero.data['ratio'] is None

        m_small = client.post(
            '/api/v1/metric-snapshots/',
            {
                'metric_key': 'continuity_small_group',
                'metric_version': 1,
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
                'numerator': '2',
                'denominator': '3',
                'unknown_count': 0,
            },
            format='json',
        )
        assert m_small.status_code == 201
        assert m_small.data['suppressed'] is True
        assert m_small.data['ratio'] is None


@pytest.mark.django_db(transaction=True)
class TestTracePostgresRls:
    def test_postgres_rls_isolation(self):
        if connection.vendor != 'postgresql':
            pytest.skip('Solo aplica en PostgreSQL')

        env = _setup_trace_env()
        client = env['client']
        assert (
            client.post(
                '/api/v1/care-journeys/',
                {'patient': str(env['patient_a'].id), 'title': 'RLS Journey'},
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
            cursor.execute('SELECT COUNT(*) FROM care_journey;')
            assert cursor.fetchone()[0] == 0

            cursor.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);", [str(env['tenant_a'].id)]
            )
            cursor.execute('SELECT COUNT(*) FROM care_journey;')
            assert cursor.fetchone()[0] == 1
            assert CareJourney.objects.count() == 1
            assert CareRequirement.objects.count() == 0
            assert Reconciliation.objects.count() == 0
            assert MetricSnapshot.objects.count() == 0
