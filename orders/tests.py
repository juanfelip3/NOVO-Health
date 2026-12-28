from datetime import date

import pytest
from django.db import DatabaseError, connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from clinical.models import Encounter, MedicalRecord
from patients.models import Patient
from practitioners.models import Practitioner, PractitionerService, Service
from tenants.models import Branch, Tenant
from terminology.models import CatalogItem, CatalogRelease

from .models import Dispensation, MedicalOrder, OrderItem, ServiceDelivery, SourceSystem


def _setup_orders_env():
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe Órdenes', tax_id='900700001-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andes Órdenes', tax_id='900700002-2')
    branch_a = Branch.objects.create(tenant=tenant_a, name='Sede Norte', municipality_code='08001')

    user_med = User.objects.create_user(email='medico.ord@caribe.co', password='ClaveSegura!2026')
    role_med = Role.objects.create(
        tenant=tenant_a,
        name='Médico y Farmacia Test',
        permissions=[
            'patients.view',
            'core.catalog.view',
            'core.practitioner.view',
            'clinical.encounter.view',
            'clinical.order.manage',
            'clinical.delivery.manage',
            'pharmacy.dispensation.manage',
        ],
    )
    mem_med = Membership.objects.create(tenant=tenant_a, user=user_med)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_med, role=role_med)

    practitioner = Practitioner.objects.create(
        tenant=tenant_a,
        membership=mem_med,
        id_type='CC',
        id_number='80011223',
        display_name='Dr. Órdenes Demo',
        specialty_code='MG',
    )
    service = Service.objects.create(
        tenant=tenant_a,
        branch=branch_a,
        name='Consulta General',
        service_code='MG-ORD',
        modality_code='intramural',
    )
    PractitionerService.objects.create(
        tenant=tenant_a,
        practitioner=practitioner,
        service=service,
        valid_from=date(2026, 1, 1),
    )

    patient_a = Patient.objects.create(tenant=tenant_a, given_names='Ana', family_names='Orden Demo')
    patient_b = Patient.objects.create(tenant=tenant_a, given_names='Luis', family_names='Otro Paciente')
    rec_a = MedicalRecord.objects.create(
        tenant=tenant_a, patient=patient_a, record_number='HC-ORD-001'
    )
    enc_a = Encounter.objects.create(
        tenant=tenant_a,
        record=rec_a,
        patient=patient_a,
        practitioner=practitioner,
        service=service,
    )

    cups_rel = CatalogRelease.objects.create(
        catalog_key='CUPS',
        version='2026-ord-test',
        valid_from=date(2026, 1, 1),
        source_url='https://example.org/cups',
        sha256='c' * 64,
        status=CatalogRelease.Status.DRAFT,
    )
    cups_item = CatalogItem.objects.create(release=cups_rel, code='902210', label='Hemograma IV')
    cups_rel.status = CatalogRelease.Status.APPROVED
    cups_rel.save()

    med_rel = CatalogRelease.objects.create(
        catalog_key='MEDICAMENTOS',
        version='2026-ord-test',
        valid_from=date(2026, 1, 1),
        source_url='https://example.org/meds',
        sha256='d' * 64,
        status=CatalogRelease.Status.DRAFT,
    )
    med_item = CatalogItem.objects.create(release=med_rel, code='MED-LOS50', label='Losartán 50mg')
    med_alt = CatalogItem.objects.create(release=med_rel, code='MED-VAL80', label='Valsartán 80mg')
    med_rel.status = CatalogRelease.Status.APPROVED
    med_rel.save()

    source_int = SourceSystem.objects.create(
        tenant=tenant_a,
        name='NOVO Interno',
        source_type=SourceSystem.SourceType.INTERNAL,
        external_namespace='novo.internal.test',
    )
    source_far = SourceSystem.objects.create(
        tenant=tenant_a,
        name='Farmacia Externa',
        source_type=SourceSystem.SourceType.PHARMACY,
        external_namespace='pharmacy.external.test',
    )

    client = APIClient()
    assert (
        client.post(
            '/api/v1/auth/login/',
            {'email': 'medico.ord@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        ).status_code
        == 200
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'practitioner': practitioner,
        'patient_a': patient_a,
        'patient_b': patient_b,
        'enc_a': enc_a,
        'cups_item': cups_item,
        'med_item': med_item,
        'med_alt': med_alt,
        'source_int': source_int,
        'source_far': source_far,
        'client': client,
    }


@pytest.mark.django_db
class TestOrdersDeliveriesAndReversals:
    def test_order_immutability_dedup_and_single_reversal(self):
        env = _setup_orders_env()
        client = env['client']

        # Crear orden en borrador
        order_res = client.post(
            '/api/v1/medical-orders/',
            {'encounter': str(env['enc_a'].id), 'author': str(env['practitioner'].id)},
            format='json',
        )
        assert order_res.status_code == 201
        order_id = order_res.data['id']

        # No puede emitirse sin líneas activas
        assert client.post(f'/api/v1/medical-orders/{order_id}/issue/', {}, format='json').status_code == 400

        # DB-29: rechazar CUPS en línea tipo medication
        bad_kind = client.post(
            '/api/v1/order-items/',
            {
                'order': order_id,
                'code': str(env['cups_item'].id),
                'kind': 'medication',
                'quantity': '10',
                'unit_code': 'TABLETA',
            },
            format='json',
        )
        assert bad_kind.status_code == 400

        # Agregar servicio (CUPS) y medicamento (MEDICAMENTOS)
        srv_item_res = client.post(
            '/api/v1/order-items/',
            {
                'order': order_id,
                'code': str(env['cups_item'].id),
                'kind': 'service',
                'quantity': '12',
                'unit_code': 'SESION',
            },
            format='json',
        )
        assert srv_item_res.status_code == 201
        srv_item_id = srv_item_res.data['id']

        med_item_res = client.post(
            '/api/v1/order-items/',
            {
                'order': order_id,
                'code': str(env['med_item'].id),
                'kind': 'medication',
                'quantity': '30',
                'unit_code': 'TABLETA',
                'dosage_instructions': '1 tableta diaria',
            },
            format='json',
        )
        assert med_item_res.status_code == 201
        med_item_id = med_item_res.data['id']

        # Emitir orden
        issued = client.post(f'/api/v1/medical-orders/{order_id}/issue/', {}, format='json')
        assert issued.status_code == 200
        assert issued.data['status'] == 'issued'

        # DB-09: intentar cambiar cantidad de orden emitida -> rechazo (400)
        mutate_issued = client.patch(
            f'/api/v1/order-items/{srv_item_id}/',
            {'quantity': '99'},
            format='json',
        )
        assert mutate_issued.status_code == 400

        # DB-09: sustituir orden emitida crea versión nueva enlazada
        superseded = client.post(f'/api/v1/medical-orders/{order_id}/supersede/', {}, format='json')
        assert superseded.status_code == 201
        assert str(superseded.data['previous_order']) == str(order_id)
        assert MedicalOrder.objects.get(id=order_id).status == MedicalOrder.Status.SUPERSEDED

        # DB-06/10: prestación efectiva de otro paciente vinculada a orden de paciente A -> rechazo
        bad_delivery = client.post(
            '/api/v1/service-deliveries/',
            {
                'patient': str(env['patient_b'].id),
                'order_item': srv_item_id,
                'code': str(env['cups_item'].id),
                'quantity': '5',
                'unit_code': 'SESION',
                'source': str(env['source_int'].id),
            },
            format='json',
        )
        assert bad_delivery.status_code == 400

        # DB-10: registrar prestación válida con external_event_key y probar deduplicación (409)
        deliv_payload = {
            'encounter': str(env['enc_a'].id),
            'patient': str(env['patient_a'].id),
            'order_item': srv_item_id,
            'code': str(env['cups_item'].id),
            'quantity': '5',
            'unit_code': 'SESION',
            'source': str(env['source_int'].id),
            'external_event_key': 'EVT-SRV-001',
        }
        deliv_ok = client.post('/api/v1/service-deliveries/', deliv_payload, format='json')
        assert deliv_ok.status_code == 201
        deliv_id = deliv_ok.data['id']

        deliv_dup = client.post('/api/v1/service-deliveries/', deliv_payload, format='json')
        assert deliv_dup.status_code == 409

        # DB-11: reverso explícito de prestación + segundo reverso rechazado (409)
        rev_ok = client.post(f'/api/v1/service-deliveries/{deliv_id}/reverse/', {}, format='json')
        assert rev_ok.status_code == 201
        assert str(rev_ok.data['reverses']) == str(deliv_id)
        assert ServiceDelivery.objects.get(id=deliv_id).status == ServiceDelivery.Status.REVERSED

        rev_again = client.post(f'/api/v1/service-deliveries/{deliv_id}/reverse/', {}, format='json')
        assert rev_again.status_code == 409

        # DB-10/11: dispensación (tolerando sustitución documentada del mismo catálogo) + dedup + reverso único
        disp_payload = {
            'order_item': med_item_id,
            'patient': str(env['patient_a'].id),
            'medication_code': str(env['med_alt'].id),
            'source': str(env['source_far'].id),
            'quantity': '30',
            'unit_code': 'TABLETA',
            'lot_ref': 'LOT-2026-01',
            'external_event_key': 'FAR-DISP-001',
        }
        disp_ok = client.post('/api/v1/dispensations/', disp_payload, format='json')
        assert disp_ok.status_code == 201
        disp_id = disp_ok.data['id']

        # Reenvío idéntico -> 409 (no sumar dos veces)
        assert client.post('/api/v1/dispensations/', disp_payload, format='json').status_code == 409

        # Reverso único de dispensación
        disp_rev = client.post(f'/api/v1/dispensations/{disp_id}/reverse/', {}, format='json')
        assert disp_rev.status_code == 201
        assert client.post(f'/api/v1/dispensations/{disp_id}/reverse/', {}, format='json').status_code == 409


@pytest.mark.django_db(transaction=True)
class TestOrdersPostgresTriggersAndRls:
    def test_postgres_triggers_and_rls(self):
        if connection.vendor != 'postgresql':
            pytest.skip('Solo aplica en PostgreSQL')

        env = _setup_orders_env()
        client = env['client']

        order_id = client.post(
            '/api/v1/medical-orders/',
            {'encounter': str(env['enc_a'].id), 'author': str(env['practitioner'].id)},
            format='json',
        ).data['id']
        srv_item_id = client.post(
            '/api/v1/order-items/',
            {
                'order': order_id,
                'code': str(env['cups_item'].id),
                'kind': 'service',
                'quantity': '4',
                'unit_code': 'SESION',
            },
            format='json',
        ).data['id']
        assert client.post(f'/api/v1/medical-orders/{order_id}/issue/', {}, format='json').status_code == 200

        deliv_id = client.post(
            '/api/v1/service-deliveries/',
            {
                'patient': str(env['patient_a'].id),
                'order_item': srv_item_id,
                'code': str(env['cups_item'].id),
                'quantity': '2',
                'unit_code': 'SESION',
                'source': str(env['source_int'].id),
            },
            format='json',
        ).data['id']

        # Trigger SQL bloquea alterar cantidad en order_item de orden emitida y borrar service_delivery
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('UPDATE order_item SET quantity = 99 WHERE id = %s;', [srv_item_id])

        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('DELETE FROM service_delivery WHERE id = %s;', [deliv_id])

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
            cursor.execute('SELECT COUNT(*) FROM medical_order;')
            assert cursor.fetchone()[0] == 0
            cursor.execute('SELECT COUNT(*) FROM service_delivery;')
            assert cursor.fetchone()[0] == 0

            cursor.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);", [str(env['tenant_a'].id)]
            )
            cursor.execute('SELECT COUNT(*) FROM medical_order;')
            assert cursor.fetchone()[0] == 1
            cursor.execute('SELECT COUNT(*) FROM service_delivery;')
            assert cursor.fetchone()[0] == 1
            assert OrderItem.objects.count() == 1
            assert Dispensation.objects.count() == 0
