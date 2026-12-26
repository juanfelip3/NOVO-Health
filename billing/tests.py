from datetime import date
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from orders.models import ServiceDelivery, SourceSystem
from patients.models import Patient, Payer
from tenants.models import Tenant
from terminology.models import CatalogItem, CatalogRelease

from .models import Contract, Invoice, InvoiceParty, Receivable


def _setup_billing_env():
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe Finanzas', tax_id='900800001-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andes Finanzas', tax_id='900800002-2')

    user_fin = User.objects.create_user(email='fact.fin@caribe.co', password='ClaveSegura!2026')
    role_fin = Role.objects.create(
        tenant=tenant_a,
        name='Facturador Test',
        permissions=['patients.view', 'core.catalog.view', 'billing.view', 'billing.manage'],
    )
    mem_fin = Membership.objects.create(tenant=tenant_a, user=user_fin)
    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_fin, role=role_fin)

    payer = Payer.objects.create(
        tenant=tenant_a, name='EPS Caribe', payer_code='EPS-FIN-01', tax_id='800123456-7'
    )
    patient_a = Patient.objects.create(tenant=tenant_a, given_names='Rosa', family_names='Finanzas A')
    patient_b = Patient.objects.create(tenant=tenant_a, given_names='Mario', family_names='Finanzas B')

    cups_rel = CatalogRelease.objects.create(
        catalog_key='CUPS',
        version='2026-fin-test',
        valid_from=date(2026, 1, 1),
        source_url='https://example.org/cups',
        sha256='e' * 64,
        status=CatalogRelease.Status.DRAFT,
    )
    cups_item = CatalogItem.objects.create(release=cups_rel, code='890201', label='Consulta general')
    cups_rel.status = CatalogRelease.Status.APPROVED
    cups_rel.save()

    source = SourceSystem.objects.create(
        tenant=tenant_a,
        name='NOVO Interno',
        source_type=SourceSystem.SourceType.INTERNAL,
        external_namespace='novo.fin.internal',
    )
    delivery_a = ServiceDelivery.objects.create(
        tenant=tenant_a,
        patient=patient_a,
        code=cups_item,
        quantity=Decimal(5),
        unit_code='SESION',
        source=source,
        status=ServiceDelivery.Status.CONFIRMED,
    )
    delivery_b = ServiceDelivery.objects.create(
        tenant=tenant_a,
        patient=patient_b,
        code=cups_item,
        quantity=Decimal(2),
        unit_code='SESION',
        source=source,
        status=ServiceDelivery.Status.CONFIRMED,
    )

    client = APIClient()
    assert (
        client.post(
            '/api/v1/auth/login/',
            {'email': 'fact.fin@caribe.co', 'password': 'ClaveSegura!2026'},
            format='json',
        ).status_code
        == 200
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'payer': payer,
        'patient_a': patient_a,
        'patient_b': patient_b,
        'cups_item': cups_item,
        'delivery_a': delivery_a,
        'delivery_b': delivery_b,
        'client': client,
    }


@pytest.mark.django_db
class TestBillingIntegrityRules:
    def test_tariffs_fev_allocations_adjustments_and_payments(self):
        env = _setup_billing_env()
        client = env['client']

        # DB-12: contrato + tarifa + rechazo de tarifa superpuesta
        contract_res = client.post(
            '/api/v1/contracts/',
            {
                'payer': str(env['payer'].id),
                'reference': 'CTR-FIN-2026',
                'modality': 'event',
                'valid_from': '2026-01-01',
                'valid_to': '2026-12-31',
            },
            format='json',
        )
        assert contract_res.status_code == 201
        contract_id = contract_res.data['id']

        tariff_res = client.post(
            '/api/v1/tariffs/',
            {
                'contract': contract_id,
                'code': str(env['cups_item'].id),
                'unit_code': 'SESION',
                'unit_price': '50000.0000',
                'valid_from': '2026-01-01',
                'valid_to': '2026-06-30',
                'version': 1,
            },
            format='json',
        )
        assert tariff_res.status_code == 201
        tariff_id = tariff_res.data['id']

        overlap_tariff = client.post(
            '/api/v1/tariffs/',
            {
                'contract': contract_id,
                'code': str(env['cups_item'].id),
                'unit_code': 'SESION',
                'unit_price': '60000.0000',
                'valid_from': '2026-06-01',
                'valid_to': '2026-12-31',
                'version': 2,
            },
            format='json',
        )
        assert overlap_tariff.status_code == 400

        # Prefactura + concepto
        inv_res = client.post(
            '/api/v1/invoices/',
            {'payer': str(env['payer'].id), 'contract': contract_id, 'currency': 'COP'},
            format='json',
        )
        assert inv_res.status_code == 201
        inv_id = inv_res.data['id']

        item_res = client.post(
            '/api/v1/invoice-items/',
            {
                'invoice': inv_id,
                'tariff': tariff_id,
                'code': str(env['cups_item'].id),
                'quantity': '5',
                'unit_code': 'SESION',
                'unit_price': '50000.0000',
                'patient': str(env['patient_a'].id),
            },
            format='json',
        )
        assert item_res.status_code == 201
        item_id = item_res.data['id']
        assert item_res.data['net_amount'] == '250000.00'

        # DB-14: prestación de otro paciente rechazada (400)
        bad_alloc_patient = client.post(
            '/api/v1/invoice-item-allocations/',
            {
                'invoice_item': item_id,
                'service_delivery': str(env['delivery_b'].id),
                'allocated_quantity': '1',
                'unit_code': 'SESION',
                'allocated_amount': '50000.00',
            },
            format='json',
        )
        assert bad_alloc_patient.status_code == 400

        # DB-15: asignar 3 y luego intentar asignar 3 más sobre prestación de 5 -> 409
        alloc_ok = client.post(
            '/api/v1/invoice-item-allocations/',
            {
                'invoice_item': item_id,
                'service_delivery': str(env['delivery_a'].id),
                'allocated_quantity': '3',
                'unit_code': 'SESION',
                'allocated_amount': '150000.00',
            },
            format='json',
        )
        assert alloc_ok.status_code == 201

        alloc_over = client.post(
            '/api/v1/invoice-item-allocations/',
            {
                'invoice_item': item_id,
                'service_delivery': str(env['delivery_a'].id),
                'allocated_quantity': '3',
                'unit_code': 'SESION',
                'allocated_amount': '150000.00',
            },
            format='json',
        )
        assert alloc_over.status_code == 409

        # DB-13: emitir factura congela emisor/comprador, crea Receivable y no fabrica CUFE
        issued = client.post(f'/api/v1/invoices/{inv_id}/issue/', {}, format='json')
        assert issued.status_code == 200, issued.data
        assert issued.data['invoice']['status'] == 'issuing'
        assert issued.data['invoice']['cufe'] is None
        assert InvoiceParty.objects.filter(invoice_id=inv_id).count() == 2
        receivable_id = issued.data['receivable']['id']
        assert issued.data['receivable']['balance_amount'] == '250000.00'

        # DB-13: intentar cambiar precio de factura emitida -> rechazo (400)
        assert (
            client.patch(
                f'/api/v1/invoice-items/{item_id}/',
                {'unit_price': '1.0000'},
                format='json',
            ).status_code
            == 400
        )

        # DB-16: nota crédito independiente reduce saldo; línea de otra factura rechazada
        inv2 = client.post(
            '/api/v1/invoices/',
            {'payer': str(env['payer'].id), 'contract': contract_id, 'currency': 'COP'},
            format='json',
        ).data['id']
        item2 = client.post(
            '/api/v1/invoice-items/',
            {
                'invoice': inv2,
                'code': str(env['cups_item'].id),
                'quantity': '1',
                'unit_code': 'SESION',
                'unit_price': '50000.0000',
            },
            format='json',
        ).data['id']

        adj_res = client.post(
            '/api/v1/billing-adjustments/',
            {
                'invoice': inv_id,
                'adjustment_type': 'credit',
                'reason_code': 'DESC-01',
                'amount': '50000.00',
            },
            format='json',
        )
        assert adj_res.status_code == 201
        adj_id = adj_res.data['id']

        # DB-16 negativa: detalle de ajuste referenciando línea de OTRA factura -> 400
        bad_adj_item = client.post(
            '/api/v1/billing-adjustment-items/',
            {
                'adjustment': adj_id,
                'invoice_item': item2,
                'amount': '50000.00',
            },
            format='json',
        )
        assert bad_adj_item.status_code == 400

        # Detalle válido + validar nota crédito -> saldo baja a 200000.00
        assert (
            client.post(
                '/api/v1/billing-adjustment-items/',
                {'adjustment': adj_id, 'invoice_item': item_id, 'amount': '50000.00'},
                format='json',
            ).status_code
            == 201
        )
        assert client.post(f'/api/v1/billing-adjustments/{adj_id}/validate/', {}, format='json').status_code == 200
        assert client.get(f'/api/v1/receivables/{receivable_id}/').data['balance_amount'] == '200000.00'

        # DB-24: pago de 100000, imputar 80000 OK y luego intentar 50000 -> 409
        pay_res = client.post(
            '/api/v1/payments/',
            {
                'payer': str(env['payer'].id),
                'reference': 'PAG-001',
                'amount': '100000.00',
                'status': 'confirmed',
            },
            format='json',
        )
        assert pay_res.status_code == 201
        pay_id = pay_res.data['id']

        assert (
            client.post(
                '/api/v1/payment-allocations/',
                {'payment': pay_id, 'receivable': receivable_id, 'amount': '80000.00'},
                format='json',
            ).status_code
            == 201
        )
        assert (
            client.post(
                '/api/v1/payment-allocations/',
                {'payment': pay_id, 'receivable': receivable_id, 'amount': '50000.00'},
                format='json',
            ).status_code
            == 409
        )
        rec_data = client.get(f'/api/v1/receivables/{receivable_id}/').data
        assert rec_data['balance_amount'] == '120000.00'
        assert rec_data['status'] == 'partial'


@pytest.mark.django_db(transaction=True)
class TestBillingPostgresTriggersAndRls:
    def test_postgres_triggers_and_rls(self):
        if connection.vendor != 'postgresql':
            pytest.skip('Solo aplica en PostgreSQL')

        env = _setup_billing_env()
        client = env['client']

        inv_id = client.post(
            '/api/v1/invoices/',
            {'payer': str(env['payer'].id), 'currency': 'COP'},
            format='json',
        ).data['id']
        item_id = client.post(
            '/api/v1/invoice-items/',
            {
                'invoice': inv_id,
                'code': str(env['cups_item'].id),
                'quantity': '1',
                'unit_code': 'SESION',
                'unit_price': '50000.0000',
            },
            format='json',
        ).data['id']
        assert client.post(f'/api/v1/invoices/{inv_id}/issue/', {}, format='json').status_code == 200

        # Trigger SQL bloquea modificar invoice_item de factura emitida
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('UPDATE invoice_item SET unit_price = 1 WHERE id = %s;', [item_id])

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
            cursor.execute('SELECT COUNT(*) FROM invoice;')
            assert cursor.fetchone()[0] == 0
            cursor.execute('SELECT COUNT(*) FROM receivable;')
            assert cursor.fetchone()[0] == 0

            cursor.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);", [str(env['tenant_a'].id)]
            )
            cursor.execute('SELECT COUNT(*) FROM invoice;')
            assert cursor.fetchone()[0] == 1
            assert Invoice.objects.count() == 1
            assert Receivable.objects.count() == 1
            assert Contract.objects.count() == 0
